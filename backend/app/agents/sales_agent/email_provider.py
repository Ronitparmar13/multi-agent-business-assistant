"""Reusable email provider interface and configurable SMTP adapter.

Security rules:
- Never logs SMTP passwords, API keys, full message bodies, or raw credentials.
- Sanitizes all SMTP/network errors before persistence or display.
- Validates sender and recipient email format and rejects header CR/LF.
- Missing SMTP configuration raises ``EmailConfigurationError`` explicitly.
"""

from __future__ import annotations

import logging
import re
import smtplib
from collections.abc import Sequence
from email.message import EmailMessage as StdEmailMessage
from email.utils import make_msgid
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from app.agents.sales_agent.schemas import is_valid_email_format
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

MAX_SANITIZED_ERROR_LENGTH = 300

_HEADER_NEWLINE_PATTERN = re.compile(r"[\r\n]")
_CREDENTIAL_KV_PATTERN = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token|authorization)\s*[:=]\s*[^\s,;'\"]+"
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+/=]+")
_SMTP_AUTH_PATTERN = re.compile(
    r"(?i)\bAUTH\s+(?:PLAIN|LOGIN|CRAM-MD5)\s+[^\r\n]+"
)
_UNIX_PATH_PATTERN = re.compile(r"(?<!\w)/(?:Users|home|etc|var|opt|tmp|root)/[^\s'\"]+")
_WINDOWS_PATH_PATTERN = re.compile(r"\b[A-Za-z]:\\[^\s'\"]+")


class EmailConfigurationError(ValueError):
    """Raised when required SMTP configuration is missing or invalid."""


class EmailValidationError(ValueError):
    """Raised when an email message fails recipient/sender/header validation."""


class OutboundEmail(BaseModel):
    """Validated outbound email payload passed to an ``EmailProvider``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    to_email: str
    from_email: str
    subject: str
    body: str
    idempotency_key: str | None = None

    def model_post_init(self, __context: object) -> None:
        if _HEADER_NEWLINE_PATTERN.search(self.to_email):
            raise EmailValidationError("Recipient email must not contain newlines.")
        if _HEADER_NEWLINE_PATTERN.search(self.from_email):
            raise EmailValidationError("Sender email must not contain newlines.")
        if _HEADER_NEWLINE_PATTERN.search(self.subject):
            raise EmailValidationError("Email subject must not contain newlines.")
        if not is_valid_email_format(self.to_email.strip()):
            raise EmailValidationError("Recipient email format is invalid.")
        if not is_valid_email_format(self.from_email.strip()):
            raise EmailValidationError("Sender email format is invalid.")
        if not self.subject.strip():
            raise EmailValidationError("Email subject must not be blank.")
        if not self.body.strip():
            raise EmailValidationError("Email body must not be blank.")


class EmailSendResult(BaseModel):
    """Result returned by an ``EmailProvider.send()`` call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    success: bool
    provider_message_id: str | None = None
    sanitized_error: str | None = None


class EmailProvider(Protocol):
    """Provider-agnostic interface for outbound follow-up delivery."""

    @property
    def from_email(self) -> str:
        ...

    def send(self, message: OutboundEmail) -> EmailSendResult:
        ...


def sanitize_email_error(
    error: BaseException | str,
    *,
    secrets: Sequence[str] = (),
) -> str:
    """Return a concise, redacted error string safe for logs and DB storage."""
    if isinstance(error, smtplib.SMTPAuthenticationError):
        raw = f"SMTP authentication failed (code {error.smtp_code})."
    elif isinstance(error, smtplib.SMTPRecipientsRefused):
        raw = "SMTP server refused recipient address."
    elif isinstance(error, smtplib.SMTPSenderRefused):
        raw = f"SMTP server refused sender address (code {error.smtp_code})."
    elif isinstance(error, smtplib.SMTPConnectError):
        raw = f"SMTP connection failed (code {error.smtp_code})."
    elif isinstance(error, smtplib.SMTPServerDisconnected):
        raw = "SMTP server disconnected unexpectedly."
    elif isinstance(error, smtplib.SMTPDataError):
        raw = f"SMTP server rejected message data (code {error.smtp_code})."
    elif isinstance(error, smtplib.SMTPException):
        raw = f"SMTP delivery error ({type(error).__name__})."
    elif isinstance(error, TimeoutError):
        raw = "SMTP delivery timed out."
    elif isinstance(error, OSError):
        raw = f"SMTP network error ({type(error).__name__})."
    else:
        raw = str(error)

    for secret in secrets:
        if secret and len(secret) >= 3:
            raw = raw.replace(secret, "[REDACTED]")
    raw = _SMTP_AUTH_PATTERN.sub("AUTH [REDACTED]", raw)
    raw = _BEARER_PATTERN.sub("Bearer [REDACTED]", raw)
    raw = _CREDENTIAL_KV_PATTERN.sub(r"\1=[REDACTED]", raw)
    raw = _UNIX_PATH_PATTERN.sub("[REDACTED_PATH]", raw)
    raw = _WINDOWS_PATH_PATTERN.sub("[REDACTED_PATH]", raw)
    raw = " ".join(raw.split())
    if not raw:
        raw = "Email delivery failed."
    if len(raw) > MAX_SANITIZED_ERROR_LENGTH:
        raw = raw[: MAX_SANITIZED_ERROR_LENGTH - 3] + "..."
    return raw


class SMTPConfig(BaseModel):
    """Typed SMTP configuration with explicit missing-value validation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    from_email: str = ""
    use_tls: bool = True
    use_ssl: bool = False
    timeout: float = 30.0

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> SMTPConfig:
        cfg = get_settings() if settings is None else settings
        return cls(
            host=cfg.smtp_host.strip(),
            port=cfg.smtp_port,
            username=cfg.smtp_username.strip(),
            password=cfg.smtp_password,
            from_email=cfg.smtp_from_email.strip(),
            use_tls=cfg.smtp_use_tls,
            use_ssl=cfg.smtp_use_ssl,
            timeout=cfg.smtp_timeout,
        )

    def validate_required(self) -> None:
        missing: list[str] = []
        if not self.host.strip():
            missing.append("SMTP_HOST")
        if not self.from_email.strip():
            missing.append("SMTP_FROM_EMAIL")
        if missing:
            raise EmailConfigurationError(
                f"Missing required SMTP configuration: {', '.join(missing)}."
            )
        if not is_valid_email_format(self.from_email.strip()):
            raise EmailConfigurationError("SMTP_FROM_EMAIL format is invalid.")
        if self.port < 1 or self.port > 65535:
            raise EmailConfigurationError("SMTP_PORT must be between 1 and 65535.")
        if self.timeout <= 0:
            raise EmailConfigurationError("SMTP_TIMEOUT must be greater than 0.")
        if self.use_tls and self.use_ssl:
            raise EmailConfigurationError(
                "SMTP_USE_TLS and SMTP_USE_SSL cannot both be true."
            )
        if bool(self.username.strip()) != bool(self.password):
            raise EmailConfigurationError(
                "SMTP_USERNAME and SMTP_PASSWORD must either both be set or both be blank."
            )


class SMTPEmailProvider:
    """Standard-library SMTP adapter implementing ``EmailProvider``."""

    def __init__(self, config: SMTPConfig | None = None) -> None:
        self._config = SMTPConfig.from_settings() if config is None else config

    @property
    def from_email(self) -> str:
        return self._config.from_email.strip()

    def validate_configuration(self) -> None:
        self._config.validate_required()

    def _build_mime_message(self, message: OutboundEmail) -> tuple[StdEmailMessage, str]:
        mime = StdEmailMessage()
        message_id = make_msgid()
        mime["Message-ID"] = message_id
        mime["From"] = message.from_email.strip()
        mime["To"] = message.to_email.strip()
        mime["Subject"] = message.subject.strip()
        if message.idempotency_key:
            mime["X-Idempotency-Key"] = _HEADER_NEWLINE_PATTERN.sub(
                "", message.idempotency_key
            )
        mime.set_content(message.body)
        return mime, message_id

    def send(self, message: OutboundEmail) -> EmailSendResult:
        self.validate_configuration()
        cfg = self._config
        secrets = (cfg.password, cfg.username)
        mime, message_id = self._build_mime_message(message)

        try:
            if cfg.use_ssl:
                with smtplib.SMTP_SSL(
                    cfg.host,
                    cfg.port,
                    timeout=cfg.timeout,
                ) as server:
                    if cfg.username and cfg.password:
                        server.login(cfg.username, cfg.password)
                    refused = server.send_message(mime)
            else:
                with smtplib.SMTP(
                    cfg.host,
                    cfg.port,
                    timeout=cfg.timeout,
                ) as server:
                    server.ehlo()
                    if cfg.use_tls:
                        server.starttls()
                        server.ehlo()
                    if cfg.username and cfg.password:
                        server.login(cfg.username, cfg.password)
                    refused = server.send_message(mime)
        except Exception as exc:
            sanitized = sanitize_email_error(exc, secrets=secrets)
            logger.warning("SMTP follow-up delivery failed: %s", sanitized)
            return EmailSendResult(
                success=False,
                provider_message_id=None,
                sanitized_error=sanitized,
            )

        if refused:
            sanitized = "SMTP server refused one or more recipients."
            logger.warning("SMTP follow-up delivery refused.")
            return EmailSendResult(
                success=False,
                provider_message_id=None,
                sanitized_error=sanitized,
            )

        logger.info("SMTP follow-up accepted with message_id=%s", message_id)
        return EmailSendResult(
            success=True,
            provider_message_id=message_id,
            sanitized_error=None,
        )


def build_smtp_provider_from_settings(
    settings: Settings | None = None,
) -> SMTPEmailProvider:
    """Create an ``SMTPEmailProvider`` configured from application settings."""
    return SMTPEmailProvider(SMTPConfig.from_settings(settings))
