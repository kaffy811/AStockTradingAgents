"""Admission regressions with disposable local PostgreSQL and Redis sockets."""
import asyncio
import os
import time
import uuid
from urllib.parse import urlsplit
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI, HTTPException
from redis.asyncio import from_url
from sqlalchemy import or_, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.security import create_access_token, decode_token
from app.core.startup_validation import validate_startup_config
from app.dependencies import bearer_scheme, get_current_user
from app.models.user import User
from app.routers import auth
from app.services import auth_rate_limit, email_login, google_accounts


def test_email_login_startup_rejects_fake_sender_and_reused_secret():
    config = settings.model_copy(update={
        'app_env': 'test', 'email_login_enabled': True, 'email_login_allowlist': 'test@qq.com',
        'email_provider': 'fake', 'email_verification_hmac_secret': settings.secret_key,
    })
    with pytest.raises(ValueError, match='independent.*sender'):
        validate_startup_config(config)


@pytest_asyncio.fixture
async def services(monkeypatch):
    database_url = os.getenv('TA_EMAIL_TEST_DATABASE_URL')
    redis_url = os.getenv('TA_EMAIL_TEST_REDIS_URL')
    if not database_url or not redis_url:
        pytest.skip('requires isolated local PostgreSQL and Redis sockets')
    url = make_url(database_url)
    assert url.database == 'email_login_test' and not url.host and str(url.query['host']).startswith('/private/tmp/')
    redis_path = urlsplit(redis_url)
    assert redis_path.scheme == 'unix' and redis_path.path.startswith('/private/tmp/')
    engine = create_async_engine(database_url)
    redis = from_url(redis_url, decode_responses=True)
    db_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as db:
        await db.run_sync(User.__table__.create)
    env = 'email-test-' + uuid.uuid4().hex
    monkeypatch.setattr(settings, 'app_env', env)
    monkeypatch.setattr(settings, 'email_login_enabled', True)
    monkeypatch.setattr(settings, 'email_login_admission_mode', 'allowlist')
    monkeypatch.setattr(settings, 'google_client_id', 'test.apps.googleusercontent.com')
    monkeypatch.setattr(settings, 'email_login_allowlist', 'trial@qq.com,linked@163.com,existing@qq.com')
    monkeypatch.setattr(settings, 'email_verification_hmac_secret', 'test-key-for-disposable-redis-only-001')
    monkeypatch.setattr(auth_rate_limit, 'get_redis', lambda: redis)
    monkeypatch.setattr(email_login, 'get_redis', lambda: redis)
    monkeypatch.setattr(auth, 'get_redis', lambda: redis)
    monkeypatch.setattr(auth, 'verify_google_token', AsyncMock(return_value={'sub': 'stable', 'email': 'existing@qq.com'}))
    monkeypatch.setattr(email_login, 'hash_password', lambda _: 'unused-test-password')
    monkeypatch.setattr(google_accounts, 'hash_password', lambda _: 'unused-test-password')
    sent = {}

    class Sender:
        async def send_verification(self, email, code):
            sent[email] = code

    monkeypatch.setattr(email_login, 'get_email_sender', Sender)
    app = FastAPI()
    app.include_router(auth.router, prefix='/api/v1')

    async def test_db():
        async with db_factory() as db:
            yield db

    async def principal(credentials=Depends(bearer_scheme)):
        identity = uuid.UUID(decode_token(credentials.credentials)['sub'])
        async with db_factory() as db:
            return await db.get(User, identity)

    app.dependency_overrides[auth.get_db] = test_db
    app.dependency_overrides[get_current_user] = principal
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://test/api/v1/') as client:
            yield client, db_factory, sent, redis
    finally:
        async with engine.begin() as db:
            await db.run_sync(User.__table__.drop)
        await engine.dispose()
        await redis.aclose()


async def start(client, email, *, token=None):
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    prefix = '/auth/email/binding' if token else '/auth/email'
    response = await client.post(f'{prefix}/challenge', json={'email': email}, headers=headers)
    assert response.status_code == 202, response.text
    return response.json()['challenge_id']


async def verify(client, email, challenge, code, *, token=None):
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    prefix = '/auth/email/binding' if token else '/auth/email'
    return await client.post(f'{prefix}/verify', json={
        'email': email, 'challenge_id': challenge, 'code': code,
    }, headers=headers)


async def test_allowlist_one_time_and_parallel_login(services):
    client, db_factory, sent, redis = services
    for google_email in ('trial@gmail.com', 'trial@googlemail.com'):
        result = await client.post('/auth/email/challenge', json={'email': google_email})
        assert result.status_code == 400 and result.json()['detail']['error_code'] == 'EMAIL_USE_GOOGLE'
    denied = await start(client, 'not-listed@qq.com')
    assert not sent
    assert (await verify(client, 'not-listed@qq.com', denied, '123456')).status_code == 401
    challenge = await start(client, 'Trial@QQ.COM')
    assert (await client.post('/auth/email/challenge', json={'email': 'trial@qq.com'})).status_code == 429
    assert (await verify(client, 'trial@qq.com', 'x' * 32, sent['trial@qq.com'])).status_code == 401
    results = await asyncio.gather(*(verify(client, 'trial@qq.com', challenge, sent['trial@qq.com']) for _ in range(2)))
    assert sorted(response.status_code for response in results) == [200, 401]
    success = next(response for response in results if response.status_code == 200)
    assert success.headers['cache-control'] == 'no-store'
    user_id = uuid.UUID(decode_token(success.json()['access_token'])['sub'])
    async with db_factory() as db:
        row = await db.get(User, user_id)
        assert row.email_login_address == 'trial@qq.com' and not row.is_admin and row.google_sub is None
    keys = await redis.keys(f'ta:{settings.app_env}:auth:*')
    assert keys and all('@' not in key for key in keys)


async def test_rejects_wrong_codes_and_fails_closed_with_redis_down(services, monkeypatch):
    client, _, sent, _ = services
    challenge = await start(client, 'trial@qq.com')
    valid = sent['trial@qq.com']
    wrong = '000001' if valid == '000000' else '000000'
    for _ in range(5):
        assert (await verify(client, 'trial@qq.com', challenge, wrong)).status_code == 401
    assert (await verify(client, 'trial@qq.com', challenge, valid)).status_code == 401
    monkeypatch.setattr(auth_rate_limit, 'get_redis', lambda: None)
    assert (await client.post('/auth/email/challenge', json={'email': 'existing@qq.com'})).status_code == 503


async def test_google_binding_preserves_identity_and_blocks_same_email_takeover(services):
    client, db_factory, sent, _ = services
    owner = uuid.uuid4()
    async with db_factory.begin() as db:
        db.add(User(id=owner, username='existing', email='existing@qq.com', google_sub='stable', hashed_password='old'))
    existing = await start(client, 'existing@qq.com')
    assert (await verify(client, 'existing@qq.com', existing, sent['existing@qq.com'])).status_code == 409
    expired = create_access_token(str(owner))
    response = await client.post('/auth/email/binding/challenge', json={'email': 'linked@163.com'},
                                 headers={'Authorization': f'Bearer {expired}'})
    assert response.status_code == 403
    assert (await client.get('/auth/google/config')).status_code == 200
    google = await client.post('/auth/google', json={'credential': 'fixed-test-google-token'})
    assert google.status_code == 200
    recent = google.json()['access_token']
    assert decode_token(recent)['email_bind_until'] > time.time()
    bound = await start(client, 'linked@163.com', token=recent)
    assert (await verify(client, 'linked@163.com', bound, sent['linked@163.com'])).status_code == 401
    assert (await verify(client, 'linked@163.com', bound, sent['linked@163.com'], token=recent)).status_code == 200
    # Simulate waiting out the resend timer without resetting any code or rate counters.
    await services[3].delete(email_login._key('linked@163.com', None, 'cooldown'))
    login = await start(client, 'linked@163.com')
    response = await verify(client, 'linked@163.com', login, sent['linked@163.com'])
    assert response.status_code == 200
    assert decode_token(response.json()['access_token'])['sub'] == str(owner)
    async with db_factory() as db:
        row = await db.get(User, owner)
        assert (row.email, row.google_sub, row.hashed_password) == ('existing@qq.com', 'stable', 'old')


async def test_concurrent_google_signup_and_email_binding_have_one_owner(services):
    _, db_factory, _, _ = services
    owner = uuid.uuid4()
    async with db_factory.begin() as db:
        db.add(User(id=owner, username='existing', email='existing@qq.com', google_sub='stable', hashed_password='old'))

    async def attempt(operation, *args):
        async with db_factory() as db:
            try:
                await operation(db, *args)
                return 200
            except HTTPException as exc:
                return exc.status_code

    address = 'linked@163.com'
    results = await asyncio.gather(attempt(email_login.bind_email, owner, address),
                                   attempt(google_accounts.resolve_google_account, {'sub': 'other', 'email': address}, 'test'))
    assert sorted(results) == [200, 409]
    async with db_factory() as db:
        owners = (await db.scalars(select(User.id).where(or_(User.email == address, User.email_login_address == address)))).all()
        assert len(owners) == 1


async def test_expired_code_and_global_send_limit(services, monkeypatch):
    client, _, sent, redis = services
    monkeypatch.setattr(settings, 'email_login_global_send_hourly_limit', 1)
    challenge = await start(client, 'trial@qq.com')
    await redis.expire(email_login._key('trial@qq.com', None, 'code'), 0)
    assert (await verify(client, 'trial@qq.com', challenge, sent['trial@qq.com'])).status_code == 401
    other = await client.post('/auth/email/challenge', json={'email': 'linked@163.com'})
    assert other.status_code == 429 and 'linked@163.com' not in sent
