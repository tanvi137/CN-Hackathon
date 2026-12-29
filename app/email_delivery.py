"""Provider-neutral email delivery boundary for account verification."""

from email.message import EmailMessage
from urllib.parse import urlsplit
import smtplib
import ssl

from app.config import settings


class EmailDeliveryUnavailable(RuntimeError):
    pass


class SMTPEmailDelivery:
    """Generic SMTP transport; configuration is optional and provider-neutral."""

    def send_verification(self, recipient: str, verification_url: str) -> None:
        self._send(
            recipient, "Verify your Project Studio email",
            "Confirm your email address for Project Studio by opening this link:",
            verification_url,
        )

    def send_invitation(self, recipient: str, invitation_url: str) -> None:
        self._send(
            recipient, "Project Studio collaboration invitation",
            "Open this link while signed in with the invited student email to accept the invitation:",
            invitation_url,
        )

    def send_password_reset(self, recipient: str, reset_url: str) -> None:
        self._send(
            recipient, "Reset your Project Studio password",
            "Reset your Project Studio password using this single-use link. It expires in 30 minutes.",
            reset_url,
        )

    def _send(self, recipient: str, subject: str, instructions: str, url: str) -> None:
        if not settings.SMTP_HOST or not settings.EMAIL_FROM or not settings.PUBLIC_APP_URL:
            raise EmailDeliveryUnavailable("Email verification delivery is not configured.")
        if settings.SMTP_USERNAME and settings.SMTP_PASSWORD is None:
            raise EmailDeliveryUnavailable("Email verification delivery is not configured.")
        if settings.SMTP_PASSWORD is not None and not settings.SMTP_USERNAME:
            raise EmailDeliveryUnavailable("Email verification delivery is not configured.")
        if settings.SMTP_HOST.strip().lower() == "smtp.gmail.com" and (
            settings.SMTP_PORT != 587
            or not settings.SMTP_STARTTLS
            or not settings.SMTP_USERNAME
            or settings.SMTP_PASSWORD is None
            or not settings.SMTP_PASSWORD.get_secret_value()
        ):
            raise EmailDeliveryUnavailable("Gmail SMTP requires port 587, STARTTLS and authentication.")

        parsed = urlsplit(settings.PUBLIC_APP_URL)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (settings.ENVIRONMENT.lower() == "production" and parsed.scheme != "https")
        ):
            raise EmailDeliveryUnavailable("Email verification delivery is not configured.")

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = settings.EMAIL_FROM
        message["To"] = recipient
        message.set_content(
            f"{instructions}\n\n{url}\n\n"
            "If you did not request this, you can ignore this message."
        )

        try:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as client:
                client.ehlo()
                if settings.SMTP_STARTTLS:
                    client.starttls(context=ssl.create_default_context())
                    client.ehlo()
                if settings.SMTP_USERNAME:
                    client.login(
                        settings.SMTP_USERNAME,
                        settings.SMTP_PASSWORD.get_secret_value(),
                    )
                client.send_message(message)
        except Exception as exc:
            # Do not preserve transport exception text; it can contain addresses
            # or server details that must not reach logs or API responses.
            raise EmailDeliveryUnavailable(type(exc).__name__) from None


def get_email_delivery() -> SMTPEmailDelivery:
    return SMTPEmailDelivery()
