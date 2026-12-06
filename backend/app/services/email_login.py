"""Verified self-service or invited email sign-in for ordinary accounts.

Requesting a code does not register, bind, trust or authorize an account. The
existing one-time verification, ownership checks and role restrictions decide
whether an account can be created or signed in.
"""
import asyncio
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timezone

from pydantic import EmailStr, TypeAdapter, ValidationError

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GOOGLE_MAIL_DOMAINS, settings
from app.core.database import get_redis
from app.core.security import hash_password
from app.models.user import User
from app.services.auth_rate_limit import auth_error, enforce_auth_limit
from app.services.email_sender import get_email_sender

CODE_TTL = 600
RESEND_SECONDS = 60
_EMAIL = TypeAdapter(EmailStr)

# Read, increment failures and consume in one Redis operation across workers.
_VERIFY = """
local value = redis.call('GET', KEYS[1])
if not value then return 0 end
local prefix = ARGV[1] .. ':'
local offset = string.len(prefix)
if string.sub(value, 1, offset) ~= prefix then return 0 end
local attempts = tonumber(string.sub(value, offset + 66))
local mismatch = 0
for i = 1, 64 do
    mismatch = bit.bor(mismatch, bit.bxor(string.byte(value, offset + i), string.byte(ARGV[2], i)))
end
if mismatch == 0 then
    redis.call('DEL', KEYS[1])
    return 1
end
if attempts >= 4 then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], string.sub(value, 1, offset + 65) .. (attempts + 1), 'KEEPTTL')
end
return 0
"""


def allowed_addresses() -> set[str]:
    return {value.strip().lower() for value in settings.email_login_allowlist.split(',') if value.strip()}


def admitted_address(email: str) -> bool:
    mode = settings.email_login_admission_mode
    return mode == 'self_service' or mode == 'allowlist' and email in allowed_addresses()


def normalize_email(email: str) -> str:
    try:
        if not isinstance(email, str) or len(email) > 254:
            raise ValueError('invalid email length')
        normalized = str(_EMAIL.validate_python(email)).lower()
    except (ValidationError, ValueError):
        raise auth_error(422, 'INVALID_AUTH_REQUEST', '请输入有效的邮箱地址。') from None
    if settings.email_login_admission_mode == 'allowlist':
        _require_non_google_email(normalized)
    return normalized


def _require_non_google_email(email: str) -> None:
    if email.rpartition('@')[2] in GOOGLE_MAIL_DOMAINS:
        raise auth_error(400, 'EMAIL_USE_GOOGLE', 'Gmail 和 Googlemail 请使用 Google 快速登录。')


def _redis():
    redis = get_redis()
    if redis is None:
        raise auth_error(503, 'AUTH_SERVICE_UNAVAILABLE', '登录服务暂不可用，请稍后重试。')
    return redis


def _key(email: str, owner: uuid.UUID | None, kind: str) -> str:
    scope = str(owner) if owner is not None and kind == 'code' else 'login'
    digest = hashlib.sha256(f'{scope}:{email}'.encode()).hexdigest()
    return f'ta:{settings.app_env}:auth:email:{kind}:{digest}'


def _digest(key: str, challenge: str, code: str) -> str:
    secret = settings.email_verification_hmac_secret.encode()
    if len(secret) < 32:
        raise RuntimeError('Email sign-in secret is not configured')
    return hmac.new(secret, f'{key}:{challenge}:{code}'.encode(), hashlib.sha256).hexdigest()


async def send_challenge(email: str, ip: str, owner: uuid.UUID | None = None) -> str:
    email = normalize_email(email)
    await enforce_auth_limit('email-send-ip', ip, settings.email_ip_send_hourly_limit, 3600)
    challenge = secrets.token_urlsafe(24)
    redis = _redis()
    cooldown = _key(email, owner, 'cooldown')
    if not await redis.set(cooldown, '1', nx=True, ex=RESEND_SECONDS):
        raise auth_error(429, 'AUTH_RATE_LIMITED', '验证码发送过于频繁，请稍后重试。',
                         headers={'Retry-After': str(max(1, await redis.ttl(cooldown)))})
    await enforce_auth_limit('email-send-address', email, 5, 3600)
    if not admitted_address(email):
        return challenge  # Same response shape without contacting the mail provider.
    await enforce_auth_limit('email-send-global', 'all', settings.email_login_global_send_hourly_limit, 3600)
    code = f'{secrets.randbelow(1_000_000):06d}'
    key = _key(email, owner, 'code')
    await redis.set(key, f'{challenge}:{_digest(key, challenge, code)}:0', ex=CODE_TTL)
    async with asyncio.timeout(12):
        await get_email_sender().send_verification(email, code)
    return challenge


async def consume_challenge(email: str, challenge: str, code: str, ip: str, owner: uuid.UUID | None = None) -> None:
    email = normalize_email(email)
    await enforce_auth_limit('email-verify-ip', ip, settings.email_ip_fail_hourly_limit, 3600)
    await enforce_auth_limit('email-verify-address', email, 12, 3600)
    key = _key(email, owner, 'code')
    if not admitted_address(email) or not await _redis().eval(_VERIFY, 1, key, challenge, _digest(key, challenge, code)):
        raise auth_error(401, 'EMAIL_CODE_INVALID', '验证码不正确、已过期或已使用。请检查后重试。')


async def lock_login_email(db: AsyncSession, email: str) -> None:
    """Serialize ownership checks across contact emails and sign-in addresses."""
    key = int.from_bytes(hashlib.sha256(f'ta:login-email:{email}'.encode()).digest()[:8], 'big', signed=True)
    await db.execute(select(func.pg_advisory_xact_lock(key)))


def email_ownership_filter(email: str):
    return or_(func.lower(User.email) == email, User.email_login_address == email)


def require_ordinary_active(user: User | None) -> None:
    if user is None or not user.is_active or user.is_admin:
        raise auth_error(403, 'EMAIL_ACCOUNT_UNAVAILABLE', '该账户暂不能使用邮箱登录，请联系管理员。')


def _collision():
    return auth_error(409, 'ACCOUNT_MIGRATION_REQUIRED', '此邮箱无法关联，请登录原账户或联系管理员核实。')


async def resolve_email_account(db: AsyncSession, email: str) -> User:
    await lock_login_email(db, email)
    user = (await db.execute(select(User).where(User.email_login_address == email).with_for_update())).scalar_one_or_none()
    if user is None:
        collision = await db.scalar(select(User.id).where(email_ownership_filter(email)).limit(1))
        if collision is not None:
            raise _collision()
        password_hash = await asyncio.to_thread(hash_password, secrets.token_urlsafe(32))
        user = User(id=uuid.uuid4(), username='email_' + secrets.token_hex(12), email=email,
                    email_login_address=email, hashed_password=password_hash, is_active=True,
                    is_admin=False, email_verified_at=datetime.now(timezone.utc))
        db.add(user)
    require_ordinary_active(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _collision() from None
    return user


async def bind_email(db: AsyncSession, user_id: uuid.UUID, email: str) -> None:
    await lock_login_email(db, email)
    user = (await db.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one_or_none()
    require_ordinary_active(user)
    if not user.google_sub or (user.email_login_address and user.email_login_address != email):
        raise auth_error(409, 'EMAIL_BINDING_UNAVAILABLE', '当前账户无法更换登录邮箱，请联系管理员。')
    collision = await db.scalar(select(User.id).where(User.id != user_id, email_ownership_filter(email)).limit(1))
    if collision is not None:
        raise _collision()
    user.email_login_address = email
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _collision() from None
