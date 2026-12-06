"""Fail closed on incomplete authentication configuration."""
import logging

from pydantic import EmailStr, TypeAdapter, ValidationError
from app.core.config import GOOGLE_MAIL_DOMAINS

log = logging.getLogger(__name__)
_PRODUCTION_ENVS = frozenset({'staging', 'production', 'prod'})


def validate_startup_config(settings) -> None:
    errors = []
    if getattr(settings, 'app_env', 'development').lower() in _PRODUCTION_ENVS:
        client = getattr(settings, 'google_client_id', '')
        if not client or not client.endswith('.apps.googleusercontent.com'):
            errors.append('GOOGLE_CLIENT_ID must be a configured Google Web application client ID.')
        if getattr(settings, 'enable_create_all', False):
            errors.append('ENABLE_CREATE_ALL must be false in staging and production.')
    if getattr(settings, 'email_login_enabled', False):
        secret = settings.email_verification_hmac_secret
        if len(secret.encode()) < 32 or secret == settings.secret_key:
            errors.append('EMAIL_VERIFICATION_HMAC_SECRET must be independent and at least 32 bytes.')
        addresses = [value.strip().lower() for value in settings.email_login_allowlist.split(',') if value.strip()]
        adapter = TypeAdapter(EmailStr)
        try:
            if getattr(settings, 'email_login_admission_mode', 'allowlist') == 'allowlist':
                if not addresses or any(adapter.validate_python(value).lower() != value for value in addresses):
                    errors.append('EMAIL_LOGIN_ALLOWLIST must contain plain email addresses.')
                if any(value.rpartition('@')[2] in GOOGLE_MAIL_DOMAINS for value in addresses):
                    errors.append('Gmail and Googlemail addresses use Google sign-in.')
            adapter.validate_python(settings.email_from)
        except ValidationError:
            errors.append('EMAIL_LOGIN_ALLOWLIST and EMAIL_FROM must contain valid email addresses.')
        provider = settings.email_provider.lower()
        if provider == 'smtp':
            if not all((settings.email_smtp_host, settings.email_smtp_username, settings.email_smtp_password)):
                errors.append('EMAIL_SMTP_HOST, EMAIL_SMTP_USERNAME and EMAIL_SMTP_PASSWORD are required.')
        elif provider not in {'resend', 'sendgrid'} or not settings.email_api_key:
            errors.append('Email sign-in requires a configured SMTP, Resend or SendGrid sender.')
    if errors:
        # Only configuration names/rules, never supplied values.
        raise ValueError('[startup_validation] ' + ' '.join(errors))
    log.info('Authentication configuration checked')
