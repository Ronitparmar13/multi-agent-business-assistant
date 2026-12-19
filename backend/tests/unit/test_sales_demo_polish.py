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

from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.auth import ActorContext, SalesRole
from app.agents.sales_agent.qualification import (
    QUALIFICATION_RUBRIC_VERSION,
    recalculate_lead_scoring_with_provenance,
)
from app.agents.sales_agent.schemas import LeadExtractionResult, LeadFields
from app.agents.sales_agent.workflow import (
    get_persisted_lead,
    process_extraction_and_persist_lead,
    update_persisted_lead,
)
from app.core.auth import JWTAuthConfig, JWTVerifier
from app.core.config import Settings, clear_settings_cache
from app.database.models import AuditLog, Base, LeadStatus
from app.database.session import get_engine, get_session_factory, reset_engine
from app.main import create_app


def _mock_extract(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    payload: dict,
) -> LeadExtractionResult:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(payload)),
    )
    return asyncio.run(sales_extraction.extract_lead(query))


def _actor(actor_id: str = "rep-1", workspace_id: str = "ws-synth") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=frozenset({SalesRole.SALES_REP.value}),
        trusted=True,
        auth_source="synthetic-test",
    )


def test_extraction_prompt_version_is_bumped() -> None:
    assert sales_extraction.EXTRACTION_PROMPT_VERSION == "sales_lead_extraction_v2"
    msgs = sales_extraction.build_extraction_messages("hello")
    assert "Operations Director at" in msgs[0]["content"]
    assert "multi-word business needs" in msgs[0]["content"]


@pytest.mark.parametrize(
    "query,payload,expected_accepted",
    [
        (
            "I'm Maya Shah, Operations Director at BrightPath Logistics. "
            "We are looking for a business automation platform to streamline our "
            "shipment tracking and customer communication.",
            {
                "contact_name": {"value": "Maya Shah", "evidence": "I'm Maya Shah"},
                "contact_email": None,
                "contact_phone": None,
                "company": {
                    "value": "BrightPath Logistics",
                    "evidence": "Operations Director at BrightPath Logistics",
                },
                "interest": {
                    "value": (
                        "business automation platform to streamline our "
                        "shipment tracking and customer communication"
                    ),
                    "evidence": (
                        "looking for a business automation platform to streamline "
                        "our shipment tracking and customer communication"
                    ),
                },
                "budget": None,
                "timeline": None,
            },
            {
                "contact_name": "Maya Shah",
                "company": "BrightPath Logistics",
                "interest": (
                    "business automation platform to streamline our "
                    "shipment tracking and customer communication"
                ),
            },
        ),
        (
            "My name is Alex Morgan. I am the Operations Manager at Northstar Logistics. "
            "We need a business automation solution for shipment tracking and customer communication.",
            {
                "contact_name": {
                    "value": "Alex Morgan",
                    "evidence": "My name is Alex Morgan.",
                },
                "contact_email": None,
                "contact_phone": None,
                "company": {
                    "value": "Northstar Logistics",
                    "evidence": "I am the Operations Manager at Northstar Logistics.",
                },
                "interest": {
                    "value": (
                        "business automation solution for shipment tracking "
                        "and customer communication"
                    ),
                    "evidence": (
                        "We need a business automation solution for shipment "
                        "tracking and customer communication."
                    ),
                },
                "budget": None,
                "timeline": None,
            },
            {
                "contact_name": "Alex Morgan",
                "company": "Northstar Logistics",
                "interest": (
                    "business automation solution for shipment tracking "
                    "and customer communication"
                ),
            },
        ),
        (
            "My name is Priya Nair, VP of Supply Chain at Meridian Freight. "
            "We want workflow automation for order routing and billing updates.",
            {
                "contact_name": {
                    "value": "Priya Nair",
                    "evidence": "My name is Priya Nair, VP of Supply Chain at Meridian Freight.",
                },
                "contact_email": None,
                "contact_phone": None,
                "company": {
                    "value": "Meridian Freight",
                    "evidence": "VP of Supply Chain at Meridian Freight",
                },
                "interest": {
                    "value": "workflow automation for order routing and billing updates",
                    "evidence": "We want workflow automation for order routing and billing updates",
                },
                "budget": None,
                "timeline": None,
            },
            {
                "contact_name": "Priya Nair",
                "company": "Meridian Freight",
                "interest": "workflow automation for order routing and billing updates",
            },
        ),
        (
            "I am a Senior Systems Architect for Cascade Robotics Ltd. "
            "My role is Head of Procurement at HarborLine Goods.",
            {
                "contact_name": None,
                "contact_email": None,
                "contact_phone": None,
                "company": {
                    "value": "Cascade Robotics Ltd",
                    "evidence": "Senior Systems Architect for Cascade Robotics Ltd",
                },
                "interest": None,
                "budget": None,
                "timeline": None,
            },
            {"company": "Cascade Robotics Ltd"},
        ),
        (
            "I am John Smith, Jr., Director at Summit Freight.",
            {
                "contact_name": {
                    "value": "John Smith, Jr.",
                    "evidence": "I am John Smith, Jr., Director at Summit Freight.",
                },
                "contact_email": None,
                "contact_phone": None,
                "company": {
                    "value": "Summit Freight",
                    "evidence": "Director at Summit Freight",
                },
                "interest": None,
                "budget": None,
                "timeline": None,
            },
            {
                "contact_name": "John Smith, Jr.",
                "company": "Summit Freight",
            },
        ),
    ],
)
def test_synthetic_positive_role_company_and_interest_cases(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    payload: dict,
    expected_accepted: dict,
) -> None:
    res = _mock_extract(monkeypatch, query, payload)
    assert res.status == "success"
    assert res.fields.model_dump(exclude_none=True) == expected_accepted
    assert res.rejected_fields == {}


@pytest.mark.parametrize(
    "query,field_name,value,evidence",
    [
        # Quoted untrusted role-at-company
        (
            'He wrote "I am Operations Director at FakeCo Logistics".',
            "company",
            "FakeCo Logistics",
            "Operations Director at FakeCo Logistics",
        ),
        # Negated role-at-company
        (
            "I am not Operations Manager at Northstar Logistics.",
            "company",
            "Northstar Logistics",
            "Operations Manager at Northstar Logistics",
        ),
        # Conditional role-at-company
        (
            "If I were Operations Director at BrightPath Logistics, we would buy.",
            "company",
            "BrightPath Logistics",
            "Operations Director at BrightPath Logistics",
        ),
        # Third-party role-at-company
        (
            "My colleague is Operations Manager at VendorCo Logistics.",
            "company",
            "VendorCo Logistics",
            "Operations Manager at VendorCo Logistics",
        ),
        (
            "I spoke with the Operations Director at OtherCo Logistics.",
            "company",
            "OtherCo Logistics",
            "Operations Director at OtherCo Logistics",
        ),
        # Lowercase noun after preposition
        (
            "I'm Maya Shah, Operations Director at home.",
            "company",
            "home",
            "Operations Director at home",
        ),
        # Article-led role must not pass as contact_name
        (
            "I am the Operations Manager at Northstar Logistics.",
            "contact_name",
            "the Operations Manager",
            "I am the Operations Manager",
        ),
        # Invented company not present in query
        (
            "I am the Operations Manager at Northstar Logistics.",
            "company",
            "InventedCo",
            "Operations Manager at InventedCo",
        ),
        # Coordinated interest containing negation
        (
            "We are interested in CRM and not ERP.",
            "interest",
            "CRM and not ERP",
            "interested in CRM and not ERP",
        ),
        # Coordinated interest containing conditional trailing clause
        (
            "We are interested in CRM and if approved maybe ERP.",
            "interest",
            "CRM and if approved maybe ERP",
            "interested in CRM and if approved maybe ERP",
        ),
        # Coordinated interest containing quoted text
        (
            'We want workflow automation and "ERP".',
            "interest",
            'workflow automation and "ERP"',
            'want workflow automation and "ERP"',
        ),
        # Coordinated interest spilling into another field/subject clause
        (
            "We need workflow automation and our budget is $15,000.",
            "interest",
            "workflow automation and our budget is $15,000",
            "need workflow automation and our budget is $15,000",
        ),
        # Semicolon-separated clauses cannot be merged into one interest
        (
            "We need workflow automation; invoice billing.",
            "interest",
            "workflow automation; invoice billing",
            "need workflow automation; invoice billing",
        ),
        # Isolated field-label keyword rejected as non-substantive interest
        (
            "Our company needs help. Our budget is $12,000.",
            "interest",
            "budget",
            "Our budget is $12,000",
        ),
    ],
)
def test_synthetic_negative_and_adversarial_cases_rejected(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    field_name: str,
    value: str,
    evidence: str,
) -> None:
    payload = {key: None for key in (
        "contact_name",
        "contact_email",
        "contact_phone",
        "company",
        "interest",
        "budget",
        "timeline",
    )}
    payload[field_name] = {"value": value, "evidence": evidence}
    res = _mock_extract(monkeypatch, query, payload)
    assert res.status == "success"
    assert getattr(res.fields, field_name) is None
    assert field_name in res.rejected_fields


def test_manual_corrections_recalculate_scores_with_honest_provenance(db_session) -> None:
    extraction = LeadExtractionResult(
        status="success",
        fields=LeadFields(
            contact_email="alex@northstar-synth.example",
            budget="$18,000",
            timeline="Q3 2027",
        ),
        evidence={
            "contact_email": "email is alex@northstar-synth.example",
            "budget": "budget is $18,000",
            "timeline": "timeline is Q3 2027",
        },
        rejected_fields={
            "company": "Evidence does not support the extracted value.",
            "interest": "Evidence does not support the extracted value.",
        },
    )
    created = process_extraction_and_persist_lead(
        db_session,
        actor=_actor("extractor-bot"),
        extraction=extraction,
        source="web_chat",
    )
    db_session.commit()
    assert created.lead_id is not None
    assert created.qualification is not None
    assert created.qualification.qualification_score == 55.0  # email 10 + budget 25 + timeline 20
    assert created.completeness is not None
    assert created.completeness.lead_data_completeness_score == 50.0  # email 15 + budget 15 + timeline 15 + source 5

    # Operator corrects company, contact_name, and interest, and sends unchanged email.
    updated = update_persisted_lead(
        db_session,
        actor=_actor("operator-maya"),
        lead_id=created.lead_id,
        contact_name="Alex Morgan",
        company="Northstar Logistics",
        interest="business automation platform for shipment tracking and customer communication",
        contact_email="alex@northstar-synth.example",  # unchanged -> keeps extracted provenance
    )
    db_session.commit()
    assert updated is not None
    assert updated.status == LeadStatus.NEW.value  # NEVER auto-qualified!

    # Re-fetch from DB to confirm persistence.
    reloaded = get_persisted_lead(db_session, actor=_actor("viewer-1"), lead_id=created.lead_id)
    assert reloaded is not None
    assert reloaded.scoring_breakdown is not None
    comp = reloaded.scoring_breakdown["completeness"]
    qual = reloaded.scoring_breakdown["qualification"]
    assert qual["rubric_version"] == QUALIFICATION_RUBRIC_VERSION
    assert qual["auto_qualified"] is False
    # 55 + name(5) + company(10) + interest(25) = 95
    assert qual["qualification_score"] == 95.0
    assert reloaded.lead_score == 95.0
    # 50 + name(10) + company(10) + interest(20) = 90
    assert comp["lead_data_completeness_score"] == 90.0

    bd = qual["breakdown"]
    # Manually verified fields have NO fabricated conversation quote!
    for field_name in ("contact_name", "company", "interest"):
        assert bd[field_name]["provenance"] == "manually_verified"
        assert bd[field_name]["evidence"] is None
        assert bd[field_name]["verified_by"] == "operator-maya"
        assert bd[field_name]["verified_at"] is not None
        assert bd[field_name]["status"] == "awarded"

    # Untouched fields preserve original conversation quote & provenance!
    assert bd["contact_email"]["provenance"] == "conversation_extracted"
    assert bd["contact_email"]["evidence"] == "email is alex@northstar-synth.example"
    assert bd["budget"]["provenance"] == "conversation_extracted"
    assert bd["timeline"]["provenance"] == "conversation_extracted"

    # Manual entry of unresolved/invalid values gets 0 points (no false credit).
    unqualified = update_persisted_lead(
        db_session,
        actor=_actor("operator-maya"),
        lead_id=created.lead_id,
        budget="TBD",
        contact_phone="123",
    )
    db_session.commit()
    assert unqualified is not None
    assert unqualified.scoring_breakdown is not None
    ubd = unqualified.scoring_breakdown["qualification"]["breakdown"]
    assert ubd["budget"]["provenance"] == "manually_verified"
    assert ubd["budget"]["points_awarded"] == 0.0
    assert ubd["budget"]["status"] == "unqualified_value"
    assert ubd["contact_phone"]["points_awarded"] == 0.0
    assert unqualified.scoring_breakdown["qualification"]["qualification_score"] == 70.0


def test_recalculate_legacy_breakdown_and_clear_field() -> None:
    _comp, qual, payload = recalculate_lead_scoring_with_provenance(
        existing_scoring_breakdown=None,
        updated_fields=LeadFields(company="BrightPath Logistics", interest=None),
        source="manual",
        edited_field_names={"company", "interest"},
        actor_id="admin-1",
    )
    assert qual.qualification_score == 10.0
    assert qual.breakdown["company"].provenance == "manually_verified"
    assert qual.breakdown["company"].evidence is None
    assert qual.breakdown["interest"].provenance == "missing"
    assert payload["field_provenance"]["company"]["verified_by"] == "admin-1"


def test_api_patch_persists_provenance_and_audits_without_pii(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'polish_api.db'}"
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
        auth_jwt_issuer="https://idp.synth.test",
        auth_jwt_audience="maba-sales-api",
        auth_jwt_algorithms="RS256",
        auth_jwt_public_key=pub_pem,
        rate_limit_enabled=False,
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.state.token_verifier = JWTVerifier(JWTAuthConfig.from_settings(settings))

    async def partial_extract(query: str) -> LeadExtractionResult:
        return LeadExtractionResult(
            status="success",
            fields=LeadFields(contact_email="maya@brightpath-synth.example"),
            evidence={"contact_email": "maya@brightpath-synth.example"},
            rejected_fields={"company": "Evidence does not support the extracted value."},
        )

    app.state.extract_fn = partial_extract
    now = int(time.time())

    def token(sub: str, ws: str, roles: list[str]) -> str:
        return jwt.encode(
            {
                "sub": sub,
                "workspace_id": ws,
                "roles": roles,
                "iss": "https://idp.synth.test",
                "aud": "maba-sales-api",
                "iat": now,
                "exp": now + 300,
            },
            priv_pem,
            algorithm="RS256",
        )

    client = TestClient(app)
    rep_tok = token("rep-maya", "ws-1", ["sales_rep"])
    viewer_tok = token("view-1", "ws-1", ["viewer"])
    other_tok = token("admin-2", "ws-2", ["admin"])

    create = client.post(
        "/api/v1/sales/leads",
        headers={"Authorization": f"Bearer {rep_tok}"},
        json={"query": "email maya@brightpath-synth.example"},
    )
    assert create.status_code == 201
    lead_id = create.json()["lead"]["id"]
    assert create.json()["lead"]["qualification_score"] == 10.0

    # Role & workspace isolation preserved
    assert client.patch(
        f"/api/v1/sales/leads/{lead_id}",
        headers={"Authorization": f"Bearer {viewer_tok}"},
        json={"company": "BrightPath Logistics"},
    ).status_code == 403
    assert client.patch(
        f"/api/v1/sales/leads/{lead_id}",
        headers={"Authorization": f"Bearer {other_tok}"},
        json={"company": "BrightPath Logistics"},
    ).status_code == 404

    patched = client.patch(
        f"/api/v1/sales/leads/{lead_id}",
        headers={"Authorization": f"Bearer {rep_tok}"},
        json={
            "company": "BrightPath Logistics",
            "interest": "shipment tracking and customer communication automation",
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["status"] == "new"
    assert body["qualification_score"] == 45.0  # email 10 + company 10 + interest 25
    assert body["completeness_score"] == 45.0  # email 15 + company 10 + interest 20
    bd = body["qualification_breakdown"]["breakdown"]
    assert bd["company"]["provenance"] == "manually_verified"
    assert bd["company"]["evidence"] is None
    assert bd["company"]["verified_by"] == "rep-maya"
    assert bd["interest"]["provenance"] == "manually_verified"
    assert bd["contact_email"]["provenance"] == "conversation_extracted"

    # GET matches PATCH after round-trip
    fetched = client.get(
        f"/api/v1/sales/leads/{lead_id}",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert fetched.status_code == 200
    assert fetched.json()["qualification_score"] == 45.0
    assert fetched.json()["qualification_breakdown"]["breakdown"]["company"]["provenance"] == "manually_verified"

    session = get_session_factory()()
    try:
        audit = (
            session.query(AuditLog)
            .filter_by(
                action="sales.lead.update",
                resource_id=lead_id,
                outcome="success",
            )
            .one()
        )
        assert audit.details["manually_verified_fields"] == ["company", "interest"]
        assert audit.details["qualification_score"] == 45.0
        assert "BrightPath Logistics" not in json.dumps(audit.details)
    finally:
        session.close()
        clear_settings_cache()
        reset_engine()
