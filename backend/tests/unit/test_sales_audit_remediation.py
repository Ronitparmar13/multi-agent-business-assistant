from __future__ import annotations

import asyncio
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.auth import ActorContext, SalesRole
from app.agents.sales_agent.schemas import LeadExtractionResult, LeadFields
from app.agents.sales_agent.workflow import (
    LeadVersionConflictError,
    process_extraction_and_persist_lead,
    update_persisted_lead,
)
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.lead_repository import get_lead, update_lead
from app.database.models import AuditLog, Base, Lead
from app.database.session import get_engine, get_session_factory, reset_engine
from app.main import create_app

_ALL_FIELDS = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "company",
    "interest",
    "budget",
    "timeline",
)


def _run_extract(monkeypatch: pytest.MonkeyPatch, query: str, proposed: dict) -> LeadExtractionResult:
    payload = {key: None for key in _ALL_FIELDS}
    payload.update(proposed)
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )
    return asyncio.run(sales_extraction.extract_lead(query))


def _actor(actor_id: str = "rep-1", workspace_id: str = "ws-remed") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=frozenset({SalesRole.SALES_REP.value}),
        trusted=True,
        auth_source="remediation-test",
    )


@pytest.mark.parametrize(
    "query,evidence",
    [
        ("I work at Acme Corp. I'm not at Acme Corp.", "I work at Acme Corp."),
        ("I work at Acme Corp. I'm not with Acme Corp.", "I work at Acme Corp."),
        ("I work at Acme Corp. I'm not sure I am at Acme Corp.", "I work at Acme Corp."),
        ("I work at Acme Corp. I'm not certain about Acme Corp.", "I work at Acme Corp."),
        ("I'm not certain about Acme Corp.", "I'm not certain about Acme Corp."),
        ("I work at Acme Corp. I\u2019m not at Acme Corp.", "I work at Acme Corp."),
        ("I work at Acme Corp. I am not with that company.", "I work at Acme Corp."),
    ],
)
def test_company_contraction_negation_and_uncertainty_rejected(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    evidence: str,
) -> None:
    res = _run_extract(
        monkeypatch,
        query,
        {"company": {"value": "Acme Corp", "evidence": evidence}},
    )
    assert res.fields.company is None
    assert "company" in res.rejected_fields


def test_unrelated_company_statement_remains_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = _run_extract(
        monkeypatch,
        "I work at Acme Corp. It is not open on Sundays.",
        {"company": {"value": "Acme Corp", "evidence": "I work at Acme Corp."}},
    )
    assert res.fields.company == "Acme Corp"
    assert res.rejected_fields == {}


@pytest.mark.parametrize(
    "query,field_name,value,evidence",
    [
        ("My name is unknown.", "contact_name", "unknown", "My name is unknown."),
        ("My name is TBD.", "contact_name", "TBD", "My name is TBD."),
        ("Contact name: not provided.", "contact_name", "not provided", "Contact name: not provided."),
        ("Contact name: N/A.", "contact_name", "N/A", "Contact name: N/A."),
        ("My name is unavailable.", "contact_name", "unavailable", "My name is unavailable."),
        ("Company: unknown.", "company", "unknown", "Company: unknown."),
        ("Our company is TBD.", "company", "TBD", "Our company is TBD."),
        ("Company: not provided.", "company", "not provided", "Company: not provided."),
        ("Company: N/A.", "company", "N/A", "Company: N/A."),
        ("Our company is unavailable.", "company", "unavailable", "Our company is unavailable."),
    ],
)
def test_unresolved_entity_placeholders_rejected(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    field_name: str,
    value: str,
    evidence: str,
) -> None:
    res = _run_extract(
        monkeypatch,
        query,
        {field_name: {"value": value, "evidence": evidence}},
    )
    assert getattr(res.fields, field_name) is None
    assert field_name in res.rejected_fields


@pytest.mark.parametrize(
    "query,company_value",
    [
        ("I work at Unknown Horizons LLC.", "Unknown Horizons LLC"),
        ("I work at NA Solutions Inc.", "NA Solutions Inc"),
        ("I work at TBD Advisory Group.", "TBD Advisory Group"),
    ],
)
def test_legitimate_company_names_containing_placeholder_words_preserved(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    company_value: str,
) -> None:
    res = _run_extract(
        monkeypatch,
        query,
        {"company": {"value": company_value, "evidence": query}},
    )
    assert res.fields.company == company_value
    assert res.rejected_fields == {}


@pytest.mark.parametrize(
    "query,value,evidence",
    [
        (
            "We are looking for an automation platform and I am unsure about it.",
            "automation platform",
            "looking for an automation platform",
        ),
        (
            "We are looking for an automation platform and I'm not sure about that.",
            "automation platform",
            "looking for an automation platform",
        ),
        (
            "We need an automation platform. I am unsure about it.",
            "automation platform",
            "need an automation platform",
        ),
        (
            "We need workflow automation. I'm not certain about workflow automation.",
            "workflow automation",
            "need workflow automation",
        ),
    ],
)
def test_uncertain_interest_with_anaphora_or_separate_sentence_rejected(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    value: str,
    evidence: str,
) -> None:
    res = _run_extract(
        monkeypatch,
        query,
        {"interest": {"value": value, "evidence": evidence}},
    )
    assert res.fields.interest is None
    assert "interest" in res.rejected_fields


def test_unrelated_uncertainty_does_not_reject_positive_interest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = _run_extract(
        monkeypatch,
        "We are looking for an automation platform. I am unsure about the timeline.",
        {
            "interest": {
                "value": "automation platform",
                "evidence": "looking for an automation platform",
            }
        },
    )
    assert res.fields.interest == "automation platform"
    assert res.rejected_fields == {}


@pytest.mark.parametrize(
    "query,expected_name,expected_company,name_evidence,co_evidence",
    [
        (
            "My name is Maya Shah Operations Director at BrightPath Logistics.",
            "Maya Shah",
            "BrightPath Logistics",
            "My name is Maya Shah",
            "Operations Director at BrightPath Logistics",
        ),
        (
            "I'm Maya Shah Jr. Operations Director at Acme Corp.",
            "Maya Shah Jr.",
            "Acme Corp",
            "I'm Maya Shah Jr.",
            "Operations Director at Acme Corp",
        ),
        (
            "My name is John Smith, Jr., Director at Summit Freight.",
            "John Smith, Jr.",
            "Summit Freight",
            "My name is John Smith, Jr.",
            "Director at Summit Freight",
        ),
        (
            "My name is John Smith Jr. Director at Summit Freight.",
            "John Smith Jr.",
            "Summit Freight",
            "My name is John Smith Jr.",
            "Director at Summit Freight",
        ),
        (
            "My name is Priya Nair, VP of Supply Chain at Meridian Freight.",
            "Priya Nair",
            "Meridian Freight",
            "My name is Priya Nair",
            "VP of Supply Chain at Meridian Freight",
        ),
    ],
)
def test_contact_name_apposition_and_generational_suffixes(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    expected_name: str,
    expected_company: str,
    name_evidence: str,
    co_evidence: str,
) -> None:
    res = _run_extract(
        monkeypatch,
        query,
        {
            "contact_name": {"value": expected_name, "evidence": name_evidence},
            "company": {"value": expected_company, "evidence": co_evidence},
        },
    )
    assert res.fields.contact_name == expected_name
    assert res.fields.company == expected_company
    assert res.rejected_fields == {}


def test_contact_name_including_title_without_comma_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = _run_extract(
        monkeypatch,
        "My name is Maya Shah Operations Director at BrightPath Logistics.",
        {
            "contact_name": {
                "value": "Maya Shah Operations Director",
                "evidence": "My name is Maya Shah Operations Director",
            }
        },
    )
    assert res.fields.contact_name is None
    assert "contact_name" in res.rejected_fields


def test_two_session_optimistic_locking_prevents_stale_score_overwrite(tmp_path) -> None:
    db_path = tmp_path / "concurrent_leads.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        future=True,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    seed = SessionLocal()
    try:
        created = process_extraction_and_persist_lead(
            seed,
            actor=_actor("extractor"),
            extraction=LeadExtractionResult(
                status="success",
                fields=LeadFields(contact_email="maya@synth-lock.example"),
                evidence={"contact_email": "maya@synth-lock.example"},
            ),
            source="web_chat",
        )
        seed.commit()
        assert created.lead_id is not None
        assert created.lead is not None
        assert created.lead.version == 1
        lead_id = created.lead_id
    finally:
        seed.close()

    # Two independent sessions observe version 1.
    s1 = SessionLocal()
    s2 = SessionLocal()
    try:
        snap1 = get_lead(s1, workspace_id="ws-remed", lead_id=lead_id)
        snap2 = get_lead(s2, workspace_id="ws-remed", lead_id=lead_id)
        assert snap1 is not None and snap1.version == 1
        assert snap2 is not None and snap2.version == 1

        # T1 updates budget using version 1 and commits -> version becomes 2.
        res1 = update_persisted_lead(
            s1,
            actor=_actor("rep-1"),
            lead_id=lead_id,
            expected_version=snap1.version,
            budget="$25,000",
        )
        s1.commit()
        assert res1 is not None
        assert res1.version == 2
        assert res1.lead_score == 35.0  # email 10 + budget 25

        # T2 attempts to update interest with stale version 1 -> MUST conflict!
        with pytest.raises(LeadVersionConflictError):
            update_persisted_lead(
                s2,
                actor=_actor("rep-2"),
                lead_id=lead_id,
                expected_version=snap2.version,
                interest="shipment tracking automation",
            )
        s2.rollback()

        # Verify T1's fields, score, provenance, and version are intact with zero stale overwrite.
        verify = SessionLocal()
        try:
            stored = verify.get(Lead, lead_id)
            assert stored is not None
            assert stored.version == 2
            assert stored.budget == "$25,000"
            assert stored.interest is None
            assert stored.lead_score == 35.0
            assert stored.scoring_breakdown is not None
            bd = stored.scoring_breakdown["qualification"]["breakdown"]
            assert bd["budget"]["provenance"] == "manually_verified"
            assert bd["budget"]["points_awarded"] == 25.0
            assert bd["interest"]["provenance"] == "missing"
            assert bd["interest"]["points_awarded"] == 0.0
            assert bd["contact_email"]["provenance"] == "conversation_extracted"
        finally:
            verify.close()

        # Also verify low-level repository rejects stale expected_version and cannot set version directly.
        with pytest.raises(LeadVersionConflictError):
            update_lead(
                s2,
                workspace_id="ws-remed",
                lead_id=lead_id,
                expected_version=1,
                company="Stale Co",
            )
        s2.rollback()
        with pytest.raises(ValueError):
            update_lead(
                s2,
                workspace_id="ws-remed",
                lead_id=lead_id,
                version=99,
            )
        s2.rollback()

        # Retry with fresh version 2 succeeds and scores BOTH budget AND interest consistently!
        res2 = update_persisted_lead(
            s2,
            actor=_actor("rep-2"),
            lead_id=lead_id,
            expected_version=2,
            interest="shipment tracking automation",
        )
        s2.commit()
        assert res2 is not None
        assert res2.version == 3
        assert res2.lead_score == 60.0  # email 10 + budget 25 + interest 25
        assert res2.budget == "$25,000"
        assert res2.interest == "shipment tracking automation"
    finally:
        s1.close()
        s2.close()
        engine.dispose()


def test_api_patch_returns_409_on_stale_expected_version(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'api_lock.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    clear_settings_cache()
    reset_engine()
    Base.metadata.create_all(get_engine())

    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")

    settings = Settings(
        database_url=db_url,
        auth_jwt_issuer="https://idp.lock.test",
        auth_jwt_audience="maba-sales-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=pub_pem,
        rate_limit_enabled=False,
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))

    async def extract_one(query: str) -> LeadExtractionResult:
        return LeadExtractionResult(
            status="success",
            fields=LeadFields(contact_email="alex@lock-synth.example"),
            evidence={"contact_email": "alex@lock-synth.example"},
        )

    app.state.extract_fn = extract_one
    now = int(time.time())
    tok = jwt.encode(
        {
            "sub": "rep-1",
            "workspace_id": "ws-lock",
            "roles": ["sales_rep"],
            "iss": "https://idp.lock.test",
            "aud": "maba-sales-api",
            "iat": now,
            "exp": now + 300,
        },
        priv_pem,
        algorithm="RS256",
    )
    headers = {"Authorization": f"Bearer {tok}"}
    client = TestClient(app)

    create = client.post("/api/v1/sales/leads", headers=headers, json={"query": "alex@lock-synth.example"})
    assert create.status_code == 201
    lead_id = create.json()["lead"]["id"]
    assert create.json()["lead"]["version"] == 1

    first = client.patch(
        f"/api/v1/sales/leads/{lead_id}",
        headers=headers,
        json={"expected_version": 1, "budget": "$30,000"},
    )
    assert first.status_code == 200
    assert first.json()["version"] == 2
    assert first.json()["qualification_score"] == 35.0

    stale = client.patch(
        f"/api/v1/sales/leads/{lead_id}",
        headers=headers,
        json={"expected_version": 1, "interest": "workflow automation"},
    )
    assert stale.status_code == 409

    # Final DB state matches first update only; conflict audited cleanly.
    fetched = client.get(f"/api/v1/sales/leads/{lead_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["version"] == 2
    assert fetched.json()["budget"] == "$30,000"
    assert fetched.json()["interest"] is None
    assert fetched.json()["qualification_score"] == 35.0

    session = get_session_factory()()
    try:
        conflicts = (
            session.query(AuditLog)
            .filter_by(action="sales.lead.update", resource_id=lead_id, outcome="conflict")
            .all()
        )
        assert len(conflicts) == 1
    finally:
        session.close()
        clear_settings_cache()
        reset_engine()
