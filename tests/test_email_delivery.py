from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from app import email_delivery


def gmail_settings(**overrides):
    values = dict(
        SMTP_HOST="smtp.gmail.com", SMTP_PORT=587, SMTP_STARTTLS=True,
        SMTP_USERNAME="test@example.com", SMTP_PASSWORD=SecretStr("test-only"),
        EMAIL_FROM="test@example.com", PUBLIC_APP_URL="http://localhost:5174",
        ENVIRONMENT="test",
    )
    return SimpleNamespace(**(values | overrides))


@pytest.mark.parametrize("overrides", [
    {"SMTP_PORT": 25}, {"SMTP_STARTTLS": False},
    {"SMTP_USERNAME": None, "SMTP_PASSWORD": None},
    {"SMTP_PASSWORD": SecretStr("")},
])
def test_gmail_rejects_insecure_configuration(monkeypatch, overrides):
    monkeypatch.setattr(email_delivery, "settings", gmail_settings(**overrides))
    smtp = MagicMock()
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", smtp)
    with pytest.raises(email_delivery.EmailDeliveryUnavailable):
        email_delivery.SMTPEmailDelivery().send_verification("student@example.com", "http://localhost:5174/verify-email")
    smtp.assert_not_called()


def test_gmail_uses_starttls_and_authentication(monkeypatch):
    monkeypatch.setattr(email_delivery, "settings", gmail_settings())
    smtp = MagicMock()
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", smtp)
    email_delivery.SMTPEmailDelivery().send_verification("student@example.com", "http://localhost:5174/verify-email")
    smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=10)
    client = smtp.return_value.__enter__.return_value
    assert [call[0] for call in client.method_calls] == ["ehlo", "starttls", "ehlo", "login", "send_message"]
