"""Public email admission: verified ordinary accounts, never unverified grants."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import func,select
from app.core.config import settings,Settings
from app.core.startup_validation import validate_startup_config
from app.models.user import User
from app.services import email_login
from tests.test_email_login import services,start,verify  # noqa: F401


def test_self_service_startup_accepts_empty_list_but_requires_real_sender_and_secret():
    base=settings.model_copy(update={'app_env':'test','email_login_enabled':True,
        'email_login_admission_mode':'self_service','email_login_allowlist':'',
        'email_provider':'smtp','email_smtp_host':'smtp.example.invalid',
        'email_smtp_username':'fixture','email_smtp_password':'fixture',
        'email_from':'noreply@example.com','email_verification_hmac_secret':'fixture-independent-mail-hmac-secret-01'})
    validate_startup_config(base)
    with pytest.raises(ValueError,match='ALLOWLIST'):
        validate_startup_config(base.model_copy(update={'email_login_admission_mode':'allowlist'}))
    with pytest.raises(ValueError,match='sender'):
        validate_startup_config(base.model_copy(update={'email_provider':'fake'}))
    with pytest.raises(ValueError,match='independent'):
        validate_startup_config(base.model_copy(update={'email_verification_hmac_secret':base.secret_key}))


@pytest.mark.parametrize('address',['new.public@163.com','new.public@qq.com','new.public@gmail.com','new.public@outlook.com'])
async def test_unlisted_addresses_receive_code_and_only_verify_creates_regular_user(services,monkeypatch,address):
    client,factory,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    before=settings.email_login_allowlist
    assert address not in email_login.allowed_addresses()
    config=await client.get('/auth/email/config')
    assert config.json()['admission_mode']=='self_service' and config.headers['cache-control']=='no-store'
    challenge=await start(client,address)
    assert address in sent
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(User))==0
    response=await verify(client,address,challenge,sent[address])
    assert response.status_code==200
    async with factory() as db:
        user=await db.scalar(select(User).where(User.email_login_address==address))
        assert user is not None and not user.is_admin and user.is_active and user.email_verified_at is not None
    assert settings.email_login_allowlist==before  # Never grow an environment ACL from raw user input.
    assert (await verify(client,address,challenge,sent[address])).status_code==401


async def test_unlisted_public_code_cannot_switch_identity_or_create_two_accounts(services,monkeypatch):
    client,factory,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    address='concurrent.public@163.com';challenge=await start(client,address)
    assert (await verify(client,'other.public@163.com',challenge,sent[address])).status_code==401
    outcomes=await asyncio.gather(*(verify(client,address,challenge,sent[address]) for _ in range(2)))
    assert sorted(x.status_code for x in outcomes)==[200,401]
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(User))==1


async def test_bad_input_and_role_injection_are_rejected_before_sender(services,monkeypatch):
    client,_,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    for body in ({'email':'not-an-email'},{'email':'a@163.com\r\nBcc:b@example.com'},
                 {'email':'new.public@163.com','is_admin':True}):
        result=await client.post('/auth/email/challenge',json=body)
        assert result.status_code==422
        assert 'Bcc:' not in result.text
    assert not sent


async def test_expiry_attempt_limit_cooldown_and_global_cap_still_apply(services,monkeypatch):
    client,_,sent,redis=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    address='limits.public@163.com';challenge=await start(client,address)
    assert (await client.post('/auth/email/challenge',json={'email':address})).status_code==429
    valid=sent[address];wrong='000001' if valid=='000000' else '000000'
    for _ in range(5):assert (await verify(client,address,challenge,wrong)).status_code==401
    assert (await verify(client,address,challenge,valid)).status_code==401
    other='expired.public@163.com';challenge=await start(client,other)
    await redis.expire(email_login._key(other,None,'code'),0)
    assert (await verify(client,other,challenge,sent[other])).status_code==401
    monkeypatch.setattr(settings,'email_login_global_send_hourly_limit',2)
    assert (await client.post('/auth/email/challenge',json={'email':'over.cap@163.com'})).status_code==429
    assert 'over.cap@163.com' not in sent


async def test_public_mode_cannot_claim_existing_google_account(services,monkeypatch):
    client,factory,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    async with factory.begin() as db:
        db.add(User(username='existing-google',email='existing@gmail.com',google_sub='existing-google-sub',hashed_password='fixture'))
    challenge=await start(client,'existing@gmail.com')
    result=await verify(client,'existing@gmail.com',challenge,sent['existing@gmail.com'])
    assert result.status_code==409
    async with factory() as db:
        row=await db.scalar(select(User))
        assert row.google_sub=='existing-google-sub' and row.email_login_address is None
        assert await db.scalar(select(func.count()).select_from(User))==1


@pytest.mark.parametrize('admin,active',[(True,True),(False,False)])
async def test_public_mode_cannot_sign_in_admin_or_inactive_account(services,monkeypatch,admin,active):
    client,factory,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    address='restricted.public@163.com'
    async with factory.begin() as db:
        db.add(User(username='restricted',email=address,email_login_address=address,
                    hashed_password='fixture',is_admin=admin,is_active=active))
    challenge=await start(client,address)
    assert (await verify(client,address,challenge,sent[address])).status_code==403


async def test_returning_to_invite_mode_invalidates_an_unlisted_pending_code(services,monkeypatch):
    client,_,sent,_=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    address='reverted.public@163.com';challenge=await start(client,address)
    monkeypatch.setattr(settings,'email_login_admission_mode','allowlist')
    assert (await verify(client,address,challenge,sent[address])).status_code==401

async def test_existing_google_owner_can_explicitly_bind_their_gmail_and_keep_identity(services,monkeypatch):
    from app.routers import auth
    from app.core.security import decode_token
    import uuid
    client,factory,sent,redis=services
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    address='bound.owner@gmail.com';owner=uuid.uuid4()
    async with factory.begin() as db:
        db.add(User(id=owner,username='google-owner',email=address,google_sub='stable',hashed_password='unchanged'))
    monkeypatch.setattr(auth,'verify_google_token',AsyncMock(return_value={'sub':'stable','email':address,'email_verified':True}))
    assert (await client.get('/auth/google/config')).status_code==200
    signed=(await client.post('/auth/google',json={'credential':'fixed-test-google-token'})).json()
    token=signed['access_token']
    challenge=await start(client,address,token=token)
    assert (await verify(client,address,challenge,sent[address])).status_code==401
    assert (await verify(client,address,challenge,sent[address],token=token)).status_code==200
    await redis.delete(email_login._key(address,None,'cooldown'))
    challenge=await start(client,address)
    signed=await verify(client,address,challenge,sent[address])
    assert signed.status_code==200 and decode_token(signed.json()['access_token'])['sub']==str(owner)
    async with factory() as db:
        user=await db.get(User,owner)
        assert user.google_sub=='stable' and user.hashed_password=='unchanged' and not user.is_admin

async def test_existing_invited_code_survives_explicit_self_service_enablement(services,monkeypatch):
    client,_,sent,_=services
    challenge=await start(client,'trial@qq.com')
    monkeypatch.setattr(settings,'email_login_admission_mode','self_service')
    assert (await verify(client,'trial@qq.com',challenge,sent['trial@qq.com'])).status_code==200
