"""Multi-agent MCP investigation workflow for e-commerce customer complaints.

Architecture:
- Coordinator: parses complaint intent, assigns tasks to specialist agents, synthesizes draft.
- Order/Item Agent (`order-agent`): queries `get_order` and `get_order_items` (and `get_seller`
  only when an unavailable order actually carries seller items).
- Payment Agent (`payment-agent`): queries `get_payments` and analyses captures/authorizations.
- Shipment Agent (`shipment-agent`): queries `get_shipment` and evaluates carrier timestamps.
- Refund Agent (`refund-agent`): queries `get_refunds` and checks refund status/SLA.
- Policy Agent (`policy-agent`): queries `get_policy` for applicable business & source rules.
- Verifier (`verifier`): validates schema invariants, money totals, entity scope, evidence
  linkage, and confidence bounds without calling any MCP tools; degrades if violated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

TIME_FMT = "%Y-%m-%d %H:%M:%S"

REFUND_INQUIRY_PHRASES = (
    "haven't received my refund",
    "have not received my refund",
    "where is the refund",
    "waiting for my refund",
    "refund status",
)
PAYMENT_PHRASES = (
    "charged twice",
    "same charge twice",
    "double charge",
    "more than one charge",
    "several payments",
    "charged more than",
    "amount taken",
    "does not match",
    "wrong with the payment",
)
CANCEL_UNAVAILABLE_PHRASES = (
    "canceled",
    "cancelled",
    "unavailable",
    "out of stock",
)


def _parse_dt(value: str | None) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    return datetime.strptime(text, TIME_FMT)


def _classify_complaint_intent(message: str) -> str:
    lowered = message.lower()
    if any(phrase in lowered for phrase in REFUND_INQUIRY_PHRASES):
        return "refund_inquiry"
    if any(phrase in lowered for phrase in PAYMENT_PHRASES):
        return "payment"
    if any(phrase in lowered for phrase in CANCEL_UNAVAILABLE_PHRASES):
        return "canceled_or_unavailable"
    return "delivery"


@dataclass
class CaseContext:
    """Per-case ledger tracking consumed MCP evidence and verified domain entities."""

    case_id: str
    trace: TraceWriter
    consumed_refs: list[str] = field(default_factory=list)
    known_orders: set[str] = field(default_factory=set)
    known_items: set[str] = field(default_factory=set)
    known_sellers: set[str] = field(default_factory=set)
    known_payments: set[str] = field(default_factory=set)
    known_shipments: set[str] = field(default_factory=set)
    known_refunds: set[str] = field(default_factory=set)

    def assign(self, target: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=target,
            decision_code=decision_code,
        )

    def consume(self, actor: str, tool_name: str, evidence: dict[str, Any]) -> str:
        ref = evidence["evidence_ref"]
        if ref not in self.consumed_refs:
            self.consumed_refs.append(ref)
        self.trace.emit(
            case_id=self.case_id,
            event_type="tool_result_consumed",
            actor=actor,
            tool_name=tool_name,
            evidence_refs=[ref],
        )
        return ref

    def handoff(self, actor: str, decision_code: str, refs: list[str] | None = None) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="handoff",
            actor=actor,
            target="coordinator",
            decision_code=decision_code,
            evidence_refs=refs,
        )

    def policy_decided(self, decision_code: str, ref: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="policy_decided",
            actor="policy-agent",
            decision_code=decision_code,
            evidence_refs=[ref],
        )


async def _run_order_lookup(
    ctx: CaseContext, gateway: ResilientGateway, order_id: str
) -> tuple[dict[str, Any], str]:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    evidence = await gateway.call("get_order", case_id=ctx.case_id, order_id=order_id)
    ref = ctx.consume("order-agent", "get_order", evidence)
    data = evidence["data"]
    if data.get("found", True) is False:
        ctx.handoff("order-agent", "ORDER_NOT_FOUND", [ref])
    else:
        ctx.known_orders.add(data["order_id"])
        ctx.handoff("order-agent", "ORDER_FOUND", [ref])
    return data, ref


async def _run_order_items_lookup(
    ctx: CaseContext, gateway: ResilientGateway, order_id: str, decision_code: str
) -> tuple[list[dict[str, Any]], str]:
    ctx.assign("order-agent", decision_code)
    evidence = await gateway.call("get_order_items", case_id=ctx.case_id, order_id=order_id)
    ref = ctx.consume("order-agent", "get_order_items", evidence)
    items = list(evidence["data"].get("items", []))
    for item in items:
        ctx.known_items.add(item["item_id"])
        ctx.known_sellers.add(item["seller_id"])
    ctx.handoff(
        "order-agent",
        "ITEMS_FOUND" if items else "NO_ITEMS_RECORDED",
        [ref],
    )
    return items, ref


async def _run_payments_lookup(
    ctx: CaseContext, gateway: ResilientGateway, order_id: str
) -> tuple[list[dict[str, Any]], str]:
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    evidence = await gateway.call("get_payments", case_id=ctx.case_id, order_id=order_id)
    ref = ctx.consume("payment-agent", "get_payments", evidence)
    payments = list(evidence["data"].get("payments", []))
    for payment in payments:
        ctx.known_payments.add(payment["payment_reference"])
    ctx.handoff("payment-agent", "PAYMENTS_ANALYZED", [ref])
    return payments, ref


async def _run_shipment_lookup(
    ctx: CaseContext, gateway: ResilientGateway, order_id: str
) -> tuple[dict[str, Any], str]:
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    evidence = await gateway.call("get_shipment", case_id=ctx.case_id, order_id=order_id)
    ref = ctx.consume("shipment-agent", "get_shipment", evidence)
    data = evidence["data"]
    if data.get("found", True) is not False and data.get("shipment_id"):
        ctx.known_shipments.add(data["shipment_id"])
        ctx.handoff("shipment-agent", "SHIPMENT_FOUND", [ref])
    else:
        ctx.handoff("shipment-agent", "SHIPMENT_NOT_FOUND", [ref])
    return data, ref


async def _run_refunds_lookup(
    ctx: CaseContext, gateway: ResilientGateway, order_id: str
) -> tuple[list[dict[str, Any]], str]:
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    evidence = await gateway.call("get_refunds", case_id=ctx.case_id, order_id=order_id)
    ref = ctx.consume("refund-agent", "get_refunds", evidence)
    refunds = list(evidence["data"].get("refunds", []))
    for refund in refunds:
        ctx.known_refunds.add(refund["refund_id"])
        if refund.get("payment_reference"):
            ctx.known_payments.add(refund["payment_reference"])
    ctx.handoff(
        "refund-agent",
        "REFUNDS_FOUND" if refunds else "NO_REFUNDS_FOUND",
        [ref],
    )
    return refunds, ref


async def _run_policy_lookup(
    ctx: CaseContext, gateway: ResilientGateway, topic: str, decision_code: str
) -> tuple[dict[str, Any], str]:
    ctx.assign("policy-agent", f"FETCH_POLICY_{topic.upper()}")
    evidence = await gateway.call("get_policy", case_id=ctx.case_id, topic=topic)
    ref = ctx.consume("policy-agent", "get_policy", evidence)
    ctx.policy_decided(decision_code, ref)
    ctx.handoff("policy-agent", f"POLICY_{topic.upper()}_APPLIED", [ref])
    return evidence["data"], ref


def _find_duplicate_capture(captured: list[dict[str, Any]]) -> dict[str, Any] | None:
    seen: dict[tuple[str, float], dict[str, Any]] = {}
    for payment in captured:
        key = (payment["authorization_id"], round(float(payment["payment_value"]), 2))
        if key in seen:
            return payment
        seen[key] = payment
    return None


def _build_output(
    *,
    case_id: str,
    primary_issue: str,
    case_status: str,
    confidence: float,
    order_ids: list[str] | None = None,
    item_ids: list[str] | None = None,
    seller_ids: list[str] | None = None,
    payment_references: list[str] | None = None,
    shipment_ids: list[str] | None = None,
    cause_code: str,
    responsible_parties: list[dict[str, str | None]],
    evidence_refs: list[str],
    data_conflicts: list[dict[str, Any]] | None = None,
    recommended_refund_brl: float = 0.0,
    refund_lines: list[dict[str, Any]] | None = None,
    resolution_actions: list[str],
) -> dict[str, Any]:
    dedup_refs = list(dict.fromkeys(evidence_refs))
    dedup_actions = list(dict.fromkeys(resolution_actions))
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": primary_issue,
            "case_status": case_status,
            "confidence": round(confidence, 4),
        },
        "affected_entities": {
            "order_ids": list(dict.fromkeys(order_ids or [])),
            "item_ids": list(dict.fromkeys(item_ids or [])),
            "seller_ids": list(dict.fromkeys(seller_ids or [])),
            "payment_references": list(dict.fromkeys(payment_references or [])),
            "shipment_ids": list(dict.fromkeys(shipment_ids or [])),
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause_code, "rank": 1}],
            "responsible_parties": responsible_parties,
        },
        "evidence_refs": dedup_refs,
        "data_conflicts": data_conflicts or [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": round(float(recommended_refund_brl), 2),
            "refund_lines": refund_lines or [],
        },
        "resolution_actions": dedup_actions,
    }


def _verify_and_finalize(ctx: CaseContext, draft: dict[str, Any]) -> dict[str, Any]:
    """Cross-check invariants before finalizing; degrade rather than guessing on violation."""
    violations: list[str] = []

    assessment = draft["assessment"]
    issue = assessment["primary_issue"]
    status = assessment["case_status"]
    confidence = assessment["confidence"]
    fin = draft["financial_resolution"]
    refund_total = round(float(fin["recommended_refund_brl"]), 2)
    lines = fin["refund_lines"]
    lines_sum = round(sum(round(float(line["amount_brl"]), 2) for line in lines), 2)
    actions = draft["resolution_actions"]
    entities = draft["affected_entities"]
    refs = draft["evidence_refs"]
    parties = draft["root_cause_analysis"]["responsible_parties"]

    if not (0.0 <= confidence <= 1.0):
        violations.append("CONFIDENCE_OUT_OF_BOUNDS")
    if abs(refund_total - lines_sum) > 1e-6 or refund_total < 0:
        violations.append("REFUND_SUM_MISMATCH")
    if status == "no_action" and (refund_total > 0 or lines):
        violations.append("NO_ACTION_WITH_REFUND")
    if status == "needs_investigation" and (refund_total > 0 or lines):
        violations.append("INVESTIGATION_WITH_REFUND")
    if status == "action_required" and (not actions or refund_total <= 0 or not lines):
        violations.append("ACTION_REQUIRED_INCOMPLETE")
    if len(actions) != len(set(actions)):
        violations.append("DUPLICATE_ACTIONS")
    if not refs or any(ref not in ctx.consumed_refs for ref in refs):
        violations.append("UNLINKED_EVIDENCE_REF")
    if issue == "insufficient_evidence" and (
        refund_total > 0
        or confidence > 0.4
        or any(entities[k] for k in entities)
    ):
        violations.append("INVALID_INSUFFICIENT_EVIDENCE_STATE")

    if not set(entities["order_ids"]).issubset(ctx.known_orders):
        violations.append("OUT_OF_SCOPE_ORDER_ENTITY")
    if not set(entities["item_ids"]).issubset(ctx.known_items):
        violations.append("OUT_OF_SCOPE_ITEM_ENTITY")
    if not set(entities["seller_ids"]).issubset(ctx.known_sellers):
        violations.append("OUT_OF_SCOPE_SELLER_ENTITY")
    if not set(entities["payment_references"]).issubset(ctx.known_payments):
        violations.append("OUT_OF_SCOPE_PAYMENT_ENTITY")
    if not set(entities["shipment_ids"]).issubset(ctx.known_shipments):
        violations.append("OUT_OF_SCOPE_SHIPMENT_ENTITY")

    for party in parties:
        if party["party_type"] == "seller":
            pid = party["party_id"]
            if not pid or pid not in entities["seller_ids"]:
                violations.append("SELLER_RESPONSIBILITY_MISMATCH")

    if violations:
        reason = violations[0]
        degraded = insufficient_evidence_output(
            ctx.case_id,
            reason=f"VERIFIER_{reason}",
            evidence_refs=ctx.consumed_refs,
        )
        ctx.trace.emit(
            case_id=ctx.case_id,
            event_type="verification_completed",
            actor="verifier",
            decision_code=f"DEGRADED_{reason}",
            evidence_refs=degraded["evidence_refs"],
        )
        return degraded

    ctx.trace.emit(
        case_id=ctx.case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code="PASS",
        evidence_refs=refs,
    )
    return draft


async def _solve_refund_case(
    ctx: CaseContext,
    gateway: ResilientGateway,
    case: dict[str, Any],
    order_id: str,
    order_ref: str,
) -> dict[str, Any] | None:
    refunds, refund_ref = await _run_refunds_lookup(ctx, gateway, order_id)
    if not refunds:
        return None
    _, policy_ref = await _run_policy_lookup(
        ctx, gateway, "refund_sla", "APPLY_REFUND_SLA_POLICY"
    )
    refs = [order_ref, refund_ref, policy_ref]
    pay_refs = [r["payment_reference"] for r in refunds if r.get("payment_reference")]

    failed = [r for r in refunds if r.get("status") == "failed"]
    if failed:
        target_refund = failed[0]
        amount = round(sum(float(r["amount"]) for r in failed), 2)
        lines = [
            {
                "reason_code": "FAILED_REFUND_REISSUE",
                "amount_brl": round(float(r["amount"]), 2),
                "entity_id": r["refund_id"],
            }
            for r in failed
        ]
        reason_suffix = str(target_refund.get("failure_reason", "GATEWAY")).upper()
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="refund_failed",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            payment_references=pay_refs,
            cause_code=f"REFUND_FAILED_{reason_suffix}",
            responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
            evidence_refs=refs,
            recommended_refund_brl=amount,
            refund_lines=lines,
            resolution_actions=["REISSUE_FAILED_REFUND"],
        )

    pending = [r for r in refunds if r.get("status") == "pending"]
    if pending:
        received_dt = _parse_dt(case.get("received_at"))
        expected_dt = _parse_dt(pending[0].get("expected_by"))
        conf = 0.95 if (not received_dt or not expected_dt or received_dt <= expected_dt) else 0.85
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="refund_pending",
            case_status="no_action",
            confidence=conf,
            order_ids=[order_id],
            payment_references=pay_refs,
            cause_code="REFUND_PENDING_WITHIN_SLA",
            responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
            evidence_refs=refs,
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["INFORM_CUSTOMER_EXPECTED_REFUND_DATE"],
        )
    return None


async def _solve_canceled_or_unavailable(
    ctx: CaseContext,
    gateway: ResilientGateway,
    order_data: dict[str, Any],
    order_ref: str,
) -> dict[str, Any]:
    order_id = order_data["order_id"]
    status = order_data.get("order_status")
    refs = [order_ref]
    item_ids: list[str] = []
    seller_ids: list[str] = []

    if status == "unavailable":
        items, items_ref = await _run_order_items_lookup(
            ctx, gateway, order_id, "CHECK_UNAVAILABLE_ITEMS"
        )
        refs.append(items_ref)
        item_ids = [item["item_id"] for item in items]
        seller_ids = sorted({item["seller_id"] for item in items})
        for sid in seller_ids:
            ctx.assign("order-agent", "LOOKUP_SELLER")
            seller_ev = await gateway.call("get_seller", case_id=ctx.case_id, seller_id=sid)
            refs.append(ctx.consume("order-agent", "get_seller", seller_ev))
            ctx.handoff("order-agent", "SELLER_FOUND", [refs[-1]])

    payments, pay_ref = await _run_payments_lookup(ctx, gateway, order_id)
    refs.append(pay_ref)
    _, policy_ref = await _run_policy_lookup(
        ctx, gateway, "refund", "APPLY_CANCELED_OR_UNAVAILABLE_REFUND_POLICY"
    )
    refs.append(policy_ref)

    captured = [p for p in payments if p.get("status") == "captured"]
    captured_total = round(sum(float(p["payment_value"]) for p in captured), 2)
    pay_refs = [p["payment_reference"] for p in captured]

    if status == "unavailable":
        parties: list[dict[str, str | None]] = (
            [{"party_type": "seller", "party_id": sid} for sid in seller_ids]
            if seller_ids
            else [{"party_type": "platform", "party_id": None}]
        )
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="unavailable_order_paid",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_refs,
            cause_code="UNAVAILABLE_ORDER_CAPTURED_PAYMENT",
            responsible_parties=parties,
            evidence_refs=refs,
            recommended_refund_brl=captured_total,
            refund_lines=[
                {
                    "reason_code": "UNAVAILABLE_ORDER_FULL_REFUND",
                    "amount_brl": captured_total,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["ISSUE_FULL_ORDER_REFUND"],
        )

    return _build_output(
        case_id=ctx.case_id,
        primary_issue="canceled_order_paid",
        case_status="action_required",
        confidence=0.95,
        order_ids=[order_id],
        payment_references=pay_refs,
        cause_code="CANCELED_ORDER_CAPTURED_PAYMENT",
        responsible_parties=[{"party_type": "platform", "party_id": None}],
        evidence_refs=refs,
        recommended_refund_brl=captured_total,
        refund_lines=[
            {
                "reason_code": "CANCELED_ORDER_FULL_REFUND",
                "amount_brl": captured_total,
                "entity_id": order_id,
            }
        ],
        resolution_actions=["ISSUE_FULL_ORDER_REFUND"],
    )


async def _solve_payment_case(
    ctx: CaseContext,
    gateway: ResilientGateway,
    order_data: dict[str, Any],
    order_ref: str,
) -> dict[str, Any]:
    order_id = order_data["order_id"]
    items, items_ref = await _run_order_items_lookup(
        ctx, gateway, order_id, "LOOKUP_ORDER_ITEMS"
    )
    payments, pay_ref = await _run_payments_lookup(ctx, gateway, order_id)
    _, policy_ref = await _run_policy_lookup(
        ctx, gateway, "payments", "APPLY_PAYMENTS_POLICY"
    )
    refs = [order_ref, items_ref, pay_ref, policy_ref]

    items_total = round(
        sum(float(i["price"]) + float(i["freight_value"]) for i in items), 2
    )
    captured = [p for p in payments if p.get("status") == "captured"]
    captured_total = round(sum(float(p["payment_value"]) for p in captured), 2)
    item_ids = [i["item_id"] for i in items]
    pay_refs = [p["payment_reference"] for p in captured]

    dup = _find_duplicate_capture(captured)
    if dup is not None:
        dup_amount = round(float(dup["payment_value"]), 2)
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="duplicate_charge",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            payment_references=pay_refs,
            cause_code="DUPLICATE_AUTHORIZATION_CAPTURE",
            responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
            evidence_refs=refs,
            recommended_refund_brl=dup_amount,
            refund_lines=[
                {
                    "reason_code": "DUPLICATE_CAPTURE_REFUND",
                    "amount_brl": dup_amount,
                    "entity_id": dup["payment_reference"],
                }
            ],
            resolution_actions=["REFUND_DUPLICATE_CAPTURE"],
        )

    diff = round(captured_total - items_total, 2)
    if diff > 0.01 and captured:
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="payment_mismatch",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            payment_references=pay_refs,
            cause_code="CAPTURED_AMOUNT_EXCEEDS_ORDER_TOTAL",
            responsible_parties=[{"party_type": "platform", "party_id": None}],
            evidence_refs=refs,
            recommended_refund_brl=diff,
            refund_lines=[
                {
                    "reason_code": "OVERCHARGE_DIFFERENCE_REFUND",
                    "amount_brl": diff,
                    "entity_id": captured[0]["payment_reference"],
                }
            ],
            resolution_actions=["REFUND_OVERCHARGE_DIFFERENCE"],
        )

    if len(captured) > 1 and abs(diff) <= 0.01:
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="valid_split_payment",
            case_status="no_action",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            payment_references=pay_refs,
            cause_code="VALID_INSTALLMENT_OR_SPLIT_CAPTURES",
            responsible_parties=[
                {"party_type": "customer", "party_id": order_data.get("customer_id")}
            ],
            evidence_refs=refs,
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["EXPLAIN_VALID_SPLIT_PAYMENT"],
        )

    return _build_output(
        case_id=ctx.case_id,
        primary_issue="unsupported_claim",
        case_status="no_action",
        confidence=0.9,
        order_ids=[order_id],
        item_ids=item_ids,
        payment_references=pay_refs,
        cause_code="PAYMENT_MATCHES_ORDER_TOTAL",
        responsible_parties=[
            {"party_type": "customer", "party_id": order_data.get("customer_id")}
        ],
        evidence_refs=refs,
        recommended_refund_brl=0.0,
        refund_lines=[],
        resolution_actions=["REJECT_UNSUPPORTED_CLAIM"],
    )


async def _solve_delivery_case(
    ctx: CaseContext,
    gateway: ResilientGateway,
    order_data: dict[str, Any],
    order_ref: str,
) -> dict[str, Any]:
    order_id = order_data["order_id"]
    shipment, shp_ref = await _run_shipment_lookup(ctx, gateway, order_id)
    refs = [order_ref, shp_ref]

    if shipment.get("found", True) is False:
        return insufficient_evidence_output(
            ctx.case_id, reason="SHIPMENT_NOT_FOUND", evidence_refs=refs
        )

    shipment_id = shipment["shipment_id"]
    order_deliv_raw = order_data.get("order_delivered_customer_date")
    ship_deliv_raw = shipment.get("delivered_at")
    conflicts: list[dict[str, Any]] = []

    if order_deliv_raw != ship_deliv_raw:
        _, src_policy_ref = await _run_policy_lookup(
            ctx, gateway, "data_sources", "RESOLVE_DELIVERY_DATE_CONFLICT"
        )
        refs.append(src_policy_ref)
        conflicts.append(
            {
                "field": "delivered_at",
                "sources": ["order", "shipment"],
                "selected_source": "shipment",
                "resolution_code": "SHIPMENT_TRACKING_AUTHORITATIVE",
            }
        )

    authoritative_deliv = _parse_dt(ship_deliv_raw) or _parse_dt(order_deliv_raw)
    estimated_dt = _parse_dt(
        shipment.get("estimated_delivery_date")
        or order_data.get("order_estimated_delivery_date")
    )
    confidence = 0.92 if conflicts else 0.95

    if authoritative_deliv is None or estimated_dt is None:
        return insufficient_evidence_output(
            ctx.case_id, reason="MISSING_DELIVERY_TIMESTAMPS", evidence_refs=refs
        )

    # Calendar-day comparison decides whether delivery to customer was late.
    is_late_to_customer = authoritative_deliv.date() > estimated_dt.date()
    if not is_late_to_customer:
        _, policy_ref = await _run_policy_lookup(
            ctx, gateway, "late_delivery", "VERIFY_ON_TIME_DELIVERY_POLICY"
        )
        refs.append(policy_ref)
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="unsupported_claim",
            case_status="no_action",
            confidence=confidence,
            order_ids=[order_id],
            shipment_ids=[shipment_id],
            cause_code="DELIVERED_ON_OR_BEFORE_ESTIMATED_DATE",
            responsible_parties=[
                {"party_type": "customer", "party_id": order_data.get("customer_id")}
            ],
            evidence_refs=refs,
            data_conflicts=conflicts,
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["REJECT_UNSUPPORTED_CLAIM"],
        )

    items, items_ref = await _run_order_items_lookup(
        ctx, gateway, order_id, "CHECK_SHIPPING_LIMITS"
    )
    refs.append(items_ref)
    _, policy_ref = await _run_policy_lookup(
        ctx, gateway, "late_delivery", "APPLY_LATE_DELIVERY_COMPENSATION_POLICY"
    )
    refs.append(policy_ref)

    freight_total = round(sum(float(i["freight_value"]) for i in items), 2)
    item_ids = [i["item_id"] for i in items]
    handed_dt = _parse_dt(shipment.get("handed_to_carrier_at"))
    item_limits = [dt for dt in (_parse_dt(i.get("shipping_limit_date")) for i in items) if dt]

    if handed_dt is None or not item_limits:
        return insufficient_evidence_output(
            ctx.case_id, reason="MISSING_CARRIER_HANDOFF_LIMITS", evidence_refs=refs
        )

    latest_limit_dt = max(item_limits)
    # Full timestamp comparison (date + time) decides seller vs logistics responsibility.
    if handed_dt > latest_limit_dt:
        seller_max_limit: dict[str, datetime] = {}
        for item in items:
            lim = _parse_dt(item.get("shipping_limit_date"))
            sid = item["seller_id"]
            if lim and (sid not in seller_max_limit or lim > seller_max_limit[sid]):
                seller_max_limit[sid] = lim
        late_sellers = sorted(
            sid for sid, lim in seller_max_limit.items() if handed_dt > lim
        ) or sorted({i["seller_id"] for i in items})
        return _build_output(
            case_id=ctx.case_id,
            primary_issue="late_delivery_seller",
            case_status="action_required",
            confidence=confidence,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=late_sellers,
            shipment_ids=[shipment_id],
            cause_code="SELLER_LATE_CARRIER_HANDOFF",
            responsible_parties=[
                {"party_type": "seller", "party_id": sid} for sid in late_sellers
            ],
            evidence_refs=refs,
            data_conflicts=conflicts,
            recommended_refund_brl=freight_total,
            refund_lines=[
                {
                    "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                    "amount_brl": freight_total,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["REFUND_SHIPPING_FREIGHT"],
        )

    return _build_output(
        case_id=ctx.case_id,
        primary_issue="late_delivery_logistics",
        case_status="action_required",
        confidence=confidence,
        order_ids=[order_id],
        item_ids=item_ids,
        shipment_ids=[shipment_id],
        cause_code="CARRIER_TRANSIT_DELAY",
        responsible_parties=[
            {"party_type": "logistics_provider", "party_id": shipment.get("carrier_id")}
        ],
        evidence_refs=refs,
        data_conflicts=conflicts,
        recommended_refund_brl=freight_total,
        refund_lines=[
            {
                "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                "amount_brl": freight_total,
                "entity_id": order_id,
            }
        ],
        resolution_actions=["REFUND_SHIPPING_FREIGHT"],
    )


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Investigate one e-commerce complaint through specialist MCP agents and a verifier."""
    case_id = case["case_id"]
    ctx = CaseContext(case_id=case_id, trace=trace)

    order_ids = case.get("referenced_order_ids") or []
    if not order_ids:
        draft = _build_output(
            case_id=case_id,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.2,
            cause_code="MISSING_ORDER_REFERENCE",
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[],
            resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"],
        )
        return _verify_and_finalize(ctx, draft)

    order_id = order_ids[0]
    order_data, order_ref = await _run_order_lookup(ctx, gateway, order_id)

    if order_data.get("found", True) is False:
        draft = _build_output(
            case_id=case_id,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.25,
            cause_code="ORDER_NOT_FOUND",
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[order_ref],
            resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"],
        )
        return _verify_and_finalize(ctx, draft)

    order_status = order_data.get("order_status")
    intent = _classify_complaint_intent(case.get("customer_message", ""))

    if intent == "refund_inquiry":
        refund_draft = await _solve_refund_case(ctx, gateway, case, order_id, order_ref)
        if refund_draft is not None:
            return _verify_and_finalize(ctx, refund_draft)

    if order_status in ("canceled", "unavailable"):
        draft = await _solve_canceled_or_unavailable(ctx, gateway, order_data, order_ref)
        return _verify_and_finalize(ctx, draft)

    if intent == "payment":
        draft = await _solve_payment_case(ctx, gateway, order_data, order_ref)
        return _verify_and_finalize(ctx, draft)

    draft = await _solve_delivery_case(ctx, gateway, order_data, order_ref)
    return _verify_and_finalize(ctx, draft)
