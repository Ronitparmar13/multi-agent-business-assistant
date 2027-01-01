"""Unit tests for HTTPS port-443 email providers (Resend / Brevo) and selector."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.sales_agent import email_provider as ep
from app.core.config import Settings


def test_build_email_provider_prefers_resend_then_brevo_then_smtp() -> None:
    s_resend = Settings(_env_file=None, resend_api_key="re_test_123")
    p_resend = ep.build_email_provider_from_settings(s_resend)
    assert isinstance(p_resend, ep.ResendEmailProvider)
    assert p_resend.from_email == "onboarding@resend.dev"

    s_brevo = Settings(_env_file=None, brevo_api_key="xkeysib_123", smtp_from_email="sales@demo.example")
    p_brevo = ep.build_email_provider_from_settings(s_brevo)
    assert isinstance(p_brevo, ep.BrevoEmailProvider)
    assert p_brevo.from_email == "sales@demo.example"

    s_smtp = Settings(_env_file=None, smtp_host="127.0.0.1", smtp_from_email="sales@demo.example")
    assert isinstance(ep.build_email_provider_from_settings(s_smtp), ep.SMTPEmailProvider)


def test_resend_provider_sends_and_redacts_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return SimpleNamespace(status_code=200, content=b'{"id":"re_msg_1"}', json=lambda: {"id": "re_msg_1"})

    monkeypatch.setattr(httpx, "post", fake_post)
    provider = ep.ResendEmailProvider(api_key="re_secret_key", from_email="onboarding@resend.dev")
    res = provider.send(
        ep.OutboundEmail(
            from_email="onboarding@resend.dev",
            to_email="buyer@example.com",
            subject="NovaBuds follow-up",
            body="Hello!",
            idempotency_key="draft-1",
        )
    )
    assert res.success is True
    assert res.provider_message_id == "re_msg_1"
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["Idempotency-Key"] == "draft-1"

    def fake_post_err(url, headers=None, json=None, timeout=None):
        return SimpleNamespace(
            status_code=403,
            content=b'{"message":"Invalid key re_secret_key"}',
            json=lambda: {"message": "Invalid key re_secret_key"},
        )

    monkeypatch.setattr(httpx, "post", fake_post_err)
    fail = provider.send(
        ep.OutboundEmail(
            from_email="onboarding@resend.dev",
            to_email="buyer@example.com",
            subject="Sub",
            body="Body",
        )
    )
    assert fail.success is False
    assert "re_secret_key" not in (fail.sanitized_error or "")
    assert "[REDACTED]" in (fail.sanitized_error or "")
