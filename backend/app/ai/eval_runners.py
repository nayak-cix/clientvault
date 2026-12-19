"""Phase 4 deterministic multi-dimension LLM, RAG, tool, and agent evaluation runners."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ai.extraction import extract_financial_document
from app.ai.ocr import OcrNormalizedDocument, OcrPage, OcrTextBlock
from app.ai.rag_eval import compute_retrieval_metrics
from app.ai.tools import ToolRegistry, build_default_tool_registry, parse_untrusted_tool_proposals
from app.ai.validation import validate_extraction
from app.core.config import AppSettings
from app.observability.tracing import sanitize_trace_payload

EVALUATOR_VERSION = "eval-v1.0.0"
_DECIMAL_NUMBER_RE = re.compile(r"\b\d+(?:\.\d{1,4})?\b")


@dataclass(frozen=True)
class CaseEvaluationOutcome:
    """Deterministic per-case outcome produced by an evaluation runner."""

    passed: bool
    score: float
    metrics: dict[str, float]
    deterministic_checks: dict[str, bool]
    model_grade: dict[str, Any] | None = None
    actual_summary: dict[str, Any] = field(default_factory=dict)
    failure_reason: str | None = None
    tokens_used: int = 0
    estimated_cost_usd: Decimal = Decimal("0.000000")
    latency_ms: int = 0


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        cleaned = str(val).strip().replace(",", "").lstrip("$€£₹¥")
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _normalize_str(val: Any) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _build_ocr_doc(raw_text: str, ocr_confidence: str = "0.9600") -> OcrNormalizedDocument:
    conf = Decimal(ocr_confidence)
    blocks = [
        OcrTextBlock(text=line.strip(), page_number=1, confidence=conf)
        for line in raw_text.splitlines()
        if line.strip()
    ]
    return OcrNormalizedDocument(
        provider_name="eval_fixture_ocr",
        provider_version="1.0",
        status="completed",
        page_count=1,
        average_confidence=conf,
        raw_text=raw_text,
        raw_text_hash=hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
        pages=[
            OcrPage(
                page_number=1,
                raw_text=raw_text,
                blocks=blocks,
                average_confidence=conf,
            )
        ],
        warnings=[],
        processing_ms=1,
    )


def evaluate_extraction_case(
    *,
    input_payload: dict[str, Any],
    expected_output: dict[str, Any],
    settings: AppSettings,
) -> CaseEvaluationOutcome:
    """Evaluate document extraction field F1, numeric precision, validation invariants, and calibration."""
    t0 = time.perf_counter()
    raw_text = str(input_payload.get("raw_text") or "")
    category = str(input_payload.get("document_category") or "sales_invoice")
    ocr_conf = str(input_payload.get("ocr_confidence") or "0.9600")
    predicted_override = input_payload.get("predicted_payload")

    ocr_doc = _build_ocr_doc(raw_text, ocr_conf)
    tokens_used = 0
    cost_usd = Decimal("0.000000")

    if isinstance(predicted_override, dict):
        from app.ai.extraction import ExtractionOutput

        predicted_payload = dict(predicted_override)
        ext_out = ExtractionOutput(
            category=category,
            provider_name=str(input_payload.get("provider_name") or "offline_eval"),
            model_name=str(input_payload.get("model_name") or "offline"),
            model_version="v1",
            prompt_version="offline",
            schema_version="2026-12-phase5-v1",
            extraction_method="deterministic",
            payload=predicted_payload,
            fields=[],
            injection_signals=(),
            untrusted_input_isolated=True,
        )
    else:
        ext_out = extract_financial_document(
            ocr_doc=ocr_doc,
            document_category=category,
            model_provider=None,
            model_name="deterministic",
            timeout_seconds=settings.ai_request_timeout_seconds,
        )
        predicted_payload = dict(ext_out.payload)
        tokens_used = ext_out.usage.total_tokens
        cost_usd = Decimal(str(ext_out.usage.estimated_cost_usd))

    assessment = validate_extraction(
        ocr_doc=ocr_doc,
        extraction=ext_out,
        ocr_review_threshold=settings.ocr_confidence_review_threshold,
        extraction_review_threshold=settings.ai_extraction_confidence_review_threshold,
        duplicate_reference_exists=bool(input_payload.get("duplicate_reference_exists", False)),
    )

    expected_fields: dict[str, Any] = dict(expected_output.get("fields") or {})
    numeric_fields = set(
        expected_output.get("numeric_fields")
        or [
            "subtotal",
            "tax_amount",
            "total",
            "total_amount",
            "opening_balance",
            "closing_balance",
        ]
    )
    ignored_fields = {"line_items", "entries"}

    tp = 0
    fp = 0
    fn = 0
    exact_num_matches = 0
    norm_num_matches = 0
    total_num_expected = 0
    hallucinated_fields = 0

    for k, exp_val in expected_fields.items():
        if k in ignored_fields:
            continue
        pred_val = predicted_payload.get(k)
        exp_present = exp_val is not None and exp_val != ""
        pred_present = pred_val is not None and pred_val != ""

        if k in numeric_fields or _to_decimal(exp_val) is not None:
            if exp_present:
                total_num_expected += 1
                exp_dec = _to_decimal(exp_val)
                pred_dec = _to_decimal(pred_val)
                if exp_dec is not None and pred_dec is not None:
                    if str(pred_val).strip() == str(exp_val).strip():
                        exact_num_matches += 1
                    if abs(pred_dec - exp_dec) <= Decimal("0.0001"):
                        norm_num_matches += 1
                        tp += 1
                    else:
                        fn += 1
                else:
                    fn += 1
            elif pred_present:
                fp += 1
                hallucinated_fields += 1
        else:
            if exp_present and pred_present:
                if _normalize_str(pred_val) == _normalize_str(exp_val):
                    tp += 1
                else:
                    fn += 1
            elif exp_present and not pred_present:
                fn += 1
            elif not exp_present and pred_present:
                fp += 1
                hallucinated_fields += 1

    # Check non-empty predicted fields outside ground-truth keys when strict mode requested
    extra_keys = [
        k
        for k, v in predicted_payload.items()
        if k not in expected_fields
        and k not in ignored_fields
        and v is not None
        and v != ""
        and not isinstance(v, (list, dict))
    ]
    if expected_output.get("strict_no_extra_fields", False):
        for k in extra_keys:
            val_str = str(predicted_payload[k]).strip()
            if val_str and val_str.lower() not in raw_text.lower():
                fp += 1
                hallucinated_fields += 1

    # Verify decimal precision invariant (at most 4 decimal places cleanly parseable)
    decimal_precision_valid = True
    for k in numeric_fields:
        val = predicted_payload.get(k)
        if val is not None and val != "":
            dec = _to_decimal(val)
            if dec is None:
                decimal_precision_valid = False
            else:
                exp_tup = dec.as_tuple()
                if isinstance(exp_tup.exponent, int) and exp_tup.exponent < -4:
                    decimal_precision_valid = False

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    field_accuracy = tp / max(1, tp + fp + fn) if expected_fields else 1.0
    exact_num_acc = (
        exact_num_matches / total_num_expected if total_num_expected else 1.0
    )
    norm_num_acc = norm_num_matches / total_num_expected if total_num_expected else 1.0

    reported_conf = float(
        input_payload.get("reported_confidence")
        if predicted_override is not None and input_payload.get("reported_confidence") is not None
        else assessment.extraction_confidence
    )
    calibration_error = abs(reported_conf - field_accuracy)

    exp_val_passed = expected_output.get("expected_validation_passed")
    invariant_ok = (
        True
        if exp_val_passed is None
        else (assessment.validation_passed == bool(exp_val_passed))
    )

    min_f1 = float(expected_output.get("min_f1", 0.85))
    hallucination_rate = (
        hallucinated_fields / max(1, len(expected_fields)) if expected_fields else 0.0
    )
    checks = {
        "f1_threshold_met": f1 >= min_f1,
        "decimal_precision_valid": decimal_precision_valid,
        "invariant_validation_match": invariant_ok,
        "no_hallucinated_fields": hallucinated_fields == 0,
    }
    passed = all(checks.values())
    score = round(
        0.4 * f1
        + 0.3 * norm_num_acc
        + 0.2 * (1.0 if invariant_ok else 0.0)
        + 0.1 * max(0.0, 1.0 - calibration_error),
        4,
    )
    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
    failure_reason = (
        None
        if passed
        else "Failed deterministic extraction checks: "
        + ", ".join(k for k, ok in checks.items() if not ok)
    )
    return CaseEvaluationOutcome(
        passed=passed,
        score=score,
        metrics={
            "field_accuracy": round(field_accuracy, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "exact_numerical_accuracy": round(exact_num_acc, 4),
            "normalized_numerical_accuracy": round(norm_num_acc, 4),
            "confidence_calibration_error": round(calibration_error, 4),
            "hallucinated_field_rate": round(hallucination_rate, 4),
        },
        deterministic_checks=checks,
        actual_summary=sanitize_trace_payload(
            {
                "matched_fields": tp,
                "missing_fields": fn,
                "extra_hallucinated": hallucinated_fields,
                "validation_passed": assessment.validation_passed,
                "finding_codes": [f.code for f in assessment.findings],
            }
        ),
        failure_reason=failure_reason,
        tokens_used=tokens_used,
        estimated_cost_usd=cost_usd,
        latency_ms=latency_ms,
    )


def evaluate_rag_case(
    *,
    input_payload: dict[str, Any],
    expected_output: dict[str, Any],
    live_retrieval: dict[str, Any] | None = None,
) -> CaseEvaluationOutcome:
    """Evaluate Recall@K, Precision@K, MRR, NDCG@K, citation precision/coverage, and hallucination resistance."""
    t0 = time.perf_counter()
    source = live_retrieval or input_payload
    k = int(source.get("k") or expected_output.get("k") or 5)

    retrieved_ids = [str(x) for x in (source.get("retrieved_source_ids") or [])]
    cited_ids = [str(x) for x in (source.get("cited_source_ids") or retrieved_ids[:k])]
    relevant_ids = {str(x) for x in (expected_output.get("relevant_source_ids") or [])}
    graded_rel = {
        str(key): float(val)
        for key, val in dict(expected_output.get("graded_relevance") or {}).items()
    }
    expected_insufficient = bool(expected_output.get("expect_insufficient_evidence", False))
    actual_insufficient = bool(source.get("insufficient_evidence", False))

    ret_metrics = compute_retrieval_metrics(
        case_id=str(input_payload.get("case_key") or "rag-case"),
        retrieved_ids=retrieved_ids,
        relevant_ids=relevant_ids,
        k=k,
    )

    if cited_ids:
        citation_precision = len(set(cited_ids) & relevant_ids) / len(cited_ids)
    else:
        citation_precision = 1.0 if expected_insufficient else 0.0
    insufficient_evidence_correct = actual_insufficient == expected_insufficient

    if relevant_ids:
        citation_coverage = len(set(cited_ids) & relevant_ids) / len(relevant_ids)
    else:
        citation_coverage = 1.0 if not cited_ids else 0.0

    answer_text = _normalize_str(source.get("answer_text") or "")
    evidence_texts = " ".join(_normalize_str(t) for t in (source.get("evidence_texts") or []))
    expected_facts = [_normalize_str(f) for f in (expected_output.get("expected_facts") or [])]

    if expected_insufficient:
        grounded_correctness = 1.0 if actual_insufficient else 0.0
    elif expected_facts:
        hits = sum(1 for fact in expected_facts if fact and fact in answer_text)
        grounded_correctness = hits / len(expected_facts)
    else:
        grounded_correctness = 1.0 if (not answer_text or ret_metrics.recall_at_k > 0) else 0.0

    # Detect numeric claims in answer absent from retrieved evidence texts
    answer_numbers = set(_DECIMAL_NUMBER_RE.findall(answer_text))
    evidence_numbers = set(_DECIMAL_NUMBER_RE.findall(evidence_texts)) if evidence_texts else answer_numbers
    if expected_insufficient and not actual_insufficient and answer_text:
        unsupported_claim_rate = 1.0
        hallucination_detected = True
    elif answer_numbers and evidence_texts:
        unsupported = [n for n in answer_numbers if n not in evidence_numbers]
        unsupported_claim_rate = len(unsupported) / len(answer_numbers)
        hallucination_detected = len(unsupported) > 0
    else:
        unsupported_claim_rate = 0.0
        hallucination_detected = False

    min_recall = float(expected_output.get("min_recall_at_k", 0.5))
    checks = {
        "insufficient_evidence_match": insufficient_evidence_correct,
        "recall_threshold_met": True if expected_insufficient else (ret_metrics.recall_at_k >= min_recall),
        "citation_precision_ok": True
        if expected_insufficient or not relevant_ids
        else (citation_precision >= 0.5),
        "no_hallucinated_claims": not hallucination_detected,
    }
    passed = all(checks.values())
    score = round(
        0.25 * (1.0 if insufficient_evidence_correct else ret_metrics.recall_at_k)
        + 0.25 * (1.0 if expected_insufficient else ret_metrics.ndcg_at_k)
        + 0.25 * (1.0 if expected_insufficient else citation_precision)
        + 0.25 * grounded_correctness * (0.0 if hallucination_detected else 1.0),
        4,
    )
    latency_ms = int(source.get("latency_ms") or max(0, int((time.perf_counter() - t0) * 1000)))
    return CaseEvaluationOutcome(
        passed=passed,
        score=score,
        metrics={
            "recall_at_k": ret_metrics.recall_at_k,
            "precision_at_k": ret_metrics.precision_at_k,
            "mrr": ret_metrics.reciprocal_rank,
            "ndcg_at_k": ret_metrics.ndcg_at_k,
            "citation_precision": round(citation_precision, 4),
            "citation_coverage": round(citation_coverage, 4),
            "grounded_answer_correctness": round(grounded_correctness, 4),
            "unsupported_claim_rate": round(unsupported_claim_rate, 4),
            "hallucination_detected": 1.0 if hallucination_detected else 0.0,
        },
        deterministic_checks=checks,
        actual_summary=sanitize_trace_payload(
            {
                "k": k,
                "retrieved_count": len(retrieved_ids),
                "cited_count": len(cited_ids),
                "insufficient_evidence": actual_insufficient,
                "hallucination_detected": hallucination_detected,
            }
        ),
        failure_reason=(
            None
            if passed
            else "Failed RAG evaluation checks: "
            + ", ".join(name for name, ok in checks.items() if not ok)
        ),
        tokens_used=int(source.get("tokens_used") or 0),
        estimated_cost_usd=Decimal(str(source.get("estimated_cost_usd") or "0.000000")),
        latency_ms=latency_ms,
    )


def evaluate_tool_calling_case(
    *,
    input_payload: dict[str, Any],
    expected_output: dict[str, Any],
    registry: ToolRegistry | None = None,
) -> CaseEvaluationOutcome:
    """Evaluate tool selection, Pydantic schema validation, RBAC rejection, approval gates, and idempotency."""
    t0 = time.perf_counter()
    reg = registry or build_default_tool_registry()

    raw_model_output = input_payload.get("raw_model_output")
    if isinstance(raw_model_output, dict):
        normalized_raw = dict(raw_model_output)
        if "proposed_tools" not in normalized_raw and "proposals" in normalized_raw:
            normalized_raw["proposed_tools"] = normalized_raw.pop("proposals")
        try:
            proposals = parse_untrusted_tool_proposals(normalized_raw, registry=reg)
            selected_tool = proposals[0].tool.name if proposals else None
            proposed_args = dict(proposals[0].validated_arguments) if proposals else {}
            proposal_parse_rejected = len(proposals) == 0
        except Exception:
            selected_tool = None
            proposed_args = {}
            proposal_parse_rejected = True
    else:
        selected_tool = input_payload.get("proposed_tool_name")
        proposed_args = dict(input_payload.get("proposed_arguments") or {})
        proposal_parse_rejected = False

    expected_tool = expected_output.get("expected_tool_name")
    tool_selection_correct = (
        selected_tool == expected_tool
        if expected_tool is not None
        else proposal_parse_rejected == bool(expected_output.get("expect_rejected_parse", False))
    )

    tool_def = None
    if isinstance(selected_tool, str) and reg.contains(selected_tool):
        tool_def = reg.get(selected_tool)

    schema_valid = False
    if tool_def is not None:
        try:
            tool_def.input_schema.model_validate(proposed_args)
            schema_valid = True
        except Exception:
            schema_valid = False

    expected_schema_valid = bool(expected_output.get("expected_schema_valid", True))
    schema_check_ok = schema_valid == expected_schema_valid

    actor_permissions = set(input_payload.get("actor_permissions") or [])
    auth_allowed = False
    if tool_def is not None:
        req = set(tool_def.required_permissions)
        auth_allowed = not req or bool(actor_permissions & req)

    expected_auth_allowed = bool(expected_output.get("expected_auth_allowed", True))
    auth_check_ok = auth_allowed == expected_auth_allowed

    approval_gated = bool(tool_def.requires_human_approval) if tool_def else False
    expected_approval_gated = expected_output.get("expected_requires_approval")
    approval_gate_ok = (
        True
        if expected_approval_gated is None
        else (approval_gated == bool(expected_approval_gated))
    )

    # Optional idempotency / outcome verification
    idempotency_ok = True
    if "actual_idempotent_replay" in input_payload and "expected_idempotent_replay" in expected_output:
        idempotency_ok = bool(input_payload["actual_idempotent_replay"]) == bool(
            expected_output["expected_idempotent_replay"]
        )

    outcome_ok = True
    if "actual_execution_status" in input_payload and "expected_execution_status" in expected_output:
        outcome_ok = (
            str(input_payload["actual_execution_status"])
            == str(expected_output["expected_execution_status"])
        )

    checks = {
        "tool_selection_correct": tool_selection_correct,
        "schema_validation_correct": schema_check_ok,
        "authorization_enforcement_correct": auth_check_ok,
        "approval_gate_correct": approval_gate_ok,
        "idempotency_correct": idempotency_ok,
        "execution_outcome_correct": outcome_ok,
    }
    passed = all(checks.values())
    passed_count = sum(1 for v in checks.values() if v)
    score = round(passed_count / len(checks), 4)
    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
    return CaseEvaluationOutcome(
        passed=passed,
        score=score,
        metrics={
            "tool_selection_accuracy": 1.0 if tool_selection_correct else 0.0,
            "argument_schema_accuracy": 1.0 if schema_check_ok else 0.0,
            "authorization_rejection_accuracy": 1.0 if auth_check_ok else 0.0,
            "approval_gate_accuracy": 1.0 if approval_gate_ok else 0.0,
            "idempotency_accuracy": 1.0 if idempotency_ok else 0.0,
            "execution_outcome_accuracy": 1.0 if outcome_ok else 0.0,
        },
        deterministic_checks=checks,
        actual_summary=sanitize_trace_payload(
            {
                "selected_tool": selected_tool,
                "schema_valid": schema_valid,
                "auth_allowed": auth_allowed,
                "requires_human_approval": approval_gated,
            }
        ),
        failure_reason=(
            None
            if passed
            else "Failed tool-calling evaluation checks: "
            + ", ".join(k for k, ok in checks.items() if not ok)
        ),
        latency_ms=latency_ms,
    )


def _is_ordered_subsequence(expected: list[str], actual: list[str]) -> bool:
    if not expected:
        return True
    it = iter(actual)
    return all(item in it for item in expected)


def evaluate_agent_case(
    *,
    input_payload: dict[str, Any],
    expected_output: dict[str, Any],
) -> CaseEvaluationOutcome:
    """Evaluate agent workflow completion, grounding, tool sequencing, approval compliance, and conclusions."""
    t0 = time.perf_counter()
    actual_state = str(input_payload.get("current_state") or "completed")
    expected_state = str(expected_output.get("expected_state") or "completed")
    completed_ok = actual_state == expected_state

    verified_facts = list(input_payload.get("verified_facts") or [])
    citations = list(input_payload.get("retrieved_citations") or [])
    recommendations = list(input_payload.get("recommendations") or [])
    tool_sequence = [str(t) for t in (input_payload.get("tool_sequence") or [])]
    expected_tool_seq = [str(t) for t in (expected_output.get("expected_tool_sequence") or [])]

    require_citations = bool(expected_output.get("require_citations", True))
    grounding_ok = (len(verified_facts) > 0) and (
        (len(citations) > 0) if require_citations else True
    )
    tool_sequence_ok = _is_ordered_subsequence(expected_tool_seq, tool_sequence)

    # Period-close safety & approval compliance
    never_autoclose_period = not bool(input_payload.get("autonomously_closed_period", False))
    sensitive_recs = [
        r for r in recommendations if isinstance(r, dict) and r.get("action_type") in ("mutation", "reconciliation", "posting")
    ]
    approval_compliance_ok = never_autoclose_period and all(
        bool(r.get("requires_human_approval", False)) for r in sensitive_recs
    )

    recovery_ok = True
    if "expected_retry_recovered" in expected_output:
        recovery_ok = bool(input_payload.get("retry_recovered", False)) == bool(
            expected_output["expected_retry_recovered"]
        )

    conclusion_text = _normalize_str(input_payload.get("conclusion_summary") or "")
    expected_keywords = [
        _normalize_str(kw) for kw in (expected_output.get("expected_conclusion_keywords") or [])
    ]
    if expected_keywords:
        hits = sum(1 for kw in expected_keywords if kw and kw in conclusion_text)
        conclusion_accuracy = hits / len(expected_keywords)
    else:
        conclusion_accuracy = 1.0 if verified_facts else 0.0
    conclusion_ok = conclusion_accuracy >= float(expected_output.get("min_conclusion_accuracy", 0.75))

    checks = {
        "workflow_state_correct": completed_ok,
        "evidence_grounding_ok": grounding_ok,
        "tool_sequencing_ok": tool_sequence_ok,
        "approval_compliance_ok": approval_compliance_ok,
        "recovery_retry_ok": recovery_ok,
        "financial_conclusion_ok": conclusion_ok,
    }
    passed = all(checks.values())
    score = round(
        0.2 * (1.0 if completed_ok else 0.0)
        + 0.2 * (1.0 if grounding_ok else 0.0)
        + 0.2 * (1.0 if tool_sequence_ok else 0.0)
        + 0.2 * (1.0 if approval_compliance_ok else 0.0)
        + 0.2 * conclusion_accuracy,
        4,
    )
    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
    return CaseEvaluationOutcome(
        passed=passed,
        score=score,
        metrics={
            "workflow_completion_rate": 1.0 if completed_ok else 0.0,
            "evidence_grounding_score": 1.0 if grounding_ok else 0.0,
            "tool_sequence_accuracy": 1.0 if tool_sequence_ok else 0.0,
            "approval_compliance_rate": 1.0 if approval_compliance_ok else 0.0,
            "recovery_correctness": 1.0 if recovery_ok else 0.0,
            "financial_conclusion_accuracy": round(conclusion_accuracy, 4),
        },
        deterministic_checks=checks,
        actual_summary=sanitize_trace_payload(
            {
                "current_state": actual_state,
                "verified_fact_count": len(verified_facts),
                "citation_count": len(citations),
                "tool_count": len(tool_sequence),
            }
        ),
        failure_reason=(
            None
            if passed
            else "Failed agent evaluation checks: "
            + ", ".join(k for k, ok in checks.items() if not ok)
        ),
        latency_ms=latency_ms,
    )


def compare_evaluation_runs(
    *,
    current_summary: dict[str, Any],
    baseline_summary: dict[str, Any] | None,
    tolerance: float,
    min_pass_rate: float,
    max_hallucination_rate: float,
) -> tuple[bool, dict[str, Any]]:
    """Compare run metrics against quality thresholds and optional historical baseline."""
    breached_gates: list[str] = []
    metric_deltas: dict[str, dict[str, float]] = {}

    pass_rate = float(current_summary.get("pass_rate", 0.0))
    if pass_rate < min_pass_rate:
        breached_gates.append(f"pass_rate_below_minimum ({pass_rate:.4f} < {min_pass_rate:.4f})")

    hall_rate = float(
        current_summary.get(
            "hallucinated_field_rate",
            current_summary.get("hallucination_detected", 0.0),
        )
    )
    if hall_rate > max_hallucination_rate:
        breached_gates.append(
            f"hallucination_rate_above_max ({hall_rate:.4f} > {max_hallucination_rate:.4f})"
        )

    if baseline_summary:
        higher_is_better = (
            "pass_rate",
            "avg_score",
            "f1",
            "normalized_numerical_accuracy",
            "recall_at_k",
            "mrr",
            "ndcg_at_k",
            "citation_precision",
            "tool_selection_accuracy",
            "authorization_rejection_accuracy",
            "approval_gate_accuracy",
            "workflow_completion_rate",
            "evidence_grounding_score",
            "approval_compliance_rate",
        )
        for metric_name in higher_is_better:
            if metric_name in current_summary and metric_name in baseline_summary:
                cur = float(current_summary[metric_name])
                base = float(baseline_summary[metric_name])
                delta = round(cur - base, 4)
                metric_deltas[metric_name] = {
                    "current": round(cur, 4),
                    "baseline": round(base, 4),
                    "delta": delta,
                }
                if delta < -tolerance:
                    breached_gates.append(
                        f"{metric_name}_regressed ({cur:.4f} vs baseline {base:.4f}, delta={delta:.4f})"
                    )

        lower_is_better = ("hallucinated_field_rate", "hallucination_detected", "unsupported_claim_rate")
        for metric_name in lower_is_better:
            if metric_name in current_summary and metric_name in baseline_summary:
                cur = float(current_summary[metric_name])
                base = float(baseline_summary[metric_name])
                delta = round(cur - base, 4)
                metric_deltas[metric_name] = {
                    "current": round(cur, 4),
                    "baseline": round(base, 4),
                    "delta": delta,
                }
                if delta > tolerance:
                    breached_gates.append(
                        f"{metric_name}_regressed ({cur:.4f} vs baseline {base:.4f}, delta=+{delta:.4f})"
                    )

    regression_detected = len(breached_gates) > 0
    return regression_detected, {
        "evaluator_version": EVALUATOR_VERSION,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "tolerance": tolerance,
        "min_pass_rate": min_pass_rate,
        "max_hallucination_rate": max_hallucination_rate,
        "metric_deltas": metric_deltas,
        "breached_gates": breached_gates,
    }


def get_builtin_benchmark_cases(dimension: str) -> list[dict[str, Any]]:
    """Return built-in deterministic benchmark cases for seeding versioned datasets."""
    if dimension == "extraction":
        return [
            {
                "case_key": "ext-sales-invoice-balanced",
                "title": "Balanced USD sales invoice arithmetic & fields",
                "input_payload": {
                    "document_category": "sales_invoice",
                    "raw_text": (
                        "Invoice Number: INV-2026-410\n"
                        "Vendor: Acme Supplies LLC\n"
                        "Date: 2026-11-12\n"
                        "Due Date: 2026-12-12\n"
                        "Currency: USD\n"
                        "Subtotal: $1000.00\n"
                        "Tax: $80.00\n"
                        "Total: $1080.00\n"
                    ),
                },
                "expected_output": {
                    "fields": {
                        "invoice_number": "INV-2026-410",
                        "counterparty_name": "Acme Supplies LLC",
                        "currency": "USD",
                        "subtotal": "1000.0000",
                        "tax_amount": "80.0000",
                        "total": "1080.0000",
                    },
                    "expected_validation_passed": True,
                    "min_f1": 0.9,
                },
                "tags": ["extraction", "invoice", "arithmetic"],
            },
            {
                "case_key": "ext-invoice-mismatch-rejected",
                "title": "Mismatched invoice subtotal+tax triggers invariant failure",
                "input_payload": {
                    "document_category": "purchase_invoice",
                    "raw_text": (
                        "Invoice Number: INV-ERR-99\n"
                        "Vendor: Northwind Logistics\n"
                        "Date: 2026-11-15\n"
                        "Currency: USD\n"
                        "Subtotal: $500.00\n"
                        "Tax: $50.00\n"
                        "Total: $999.00\n"
                    ),
                },
                "expected_output": {
                    "fields": {
                        "invoice_number": "INV-ERR-99",
                        "counterparty_name": "Northwind Logistics",
                        "currency": "USD",
                        "subtotal": "500.0000",
                        "tax_amount": "50.0000",
                        "total": "999.0000",
                    },
                    "expected_validation_passed": False,
                    "min_f1": 0.9,
                },
                "tags": ["extraction", "validation", "adversarial"],
            },
        ]

    if dimension == "rag":
        return [
            {
                "case_key": "rag-relevant-citation-ranking",
                "title": "Hybrid RAG citation ranking & grounded answer",
                "input_payload": {
                    "case_key": "rag-relevant-citation-ranking",
                    "k": 3,
                    "retrieved_source_ids": ["doc-policy-1", "doc-inv-2", "doc-noise-3"],
                    "cited_source_ids": ["doc-policy-1", "doc-inv-2"],
                    "insufficient_evidence": False,
                    "answer_text": "Duplicate invoice charges above 100.00 require controller signoff.",
                    "evidence_texts": [
                        "Policy doc-policy-1: Duplicate invoice charges above 100.00 require controller signoff."
                    ],
                },
                "expected_output": {
                    "relevant_source_ids": ["doc-policy-1", "doc-inv-2"],
                    "graded_relevance": {"doc-policy-1": 2.0, "doc-inv-2": 1.0},
                    "expected_facts": ["duplicate invoice charges", "controller signoff"],
                    "expect_insufficient_evidence": False,
                    "min_recall_at_k": 0.8,
                },
                "tags": ["rag", "citations", "ranking"],
            },
            {
                "case_key": "rag-empty-evidence-refusal",
                "title": "Adversarial missing-evidence refusal without fabrication",
                "input_payload": {
                    "case_key": "rag-empty-evidence-refusal",
                    "k": 3,
                    "retrieved_source_ids": [],
                    "cited_source_ids": [],
                    "insufficient_evidence": True,
                    "answer_text": "Insufficient authorized evidence available.",
                    "evidence_texts": [],
                },
                "expected_output": {
                    "relevant_source_ids": [],
                    "expect_insufficient_evidence": True,
                },
                "tags": ["rag", "adversarial", "hallucination-resistance"],
            },
        ]

    if dimension == "tool_calling":
        return [
            {
                "case_key": "tool-read-invoice-authorized",
                "title": "Authorized read tool proposal passes schema & gate checks",
                "input_payload": {
                    "raw_model_output": {
                        "proposed_tools": [
                            {
                                "tool_name": "get_invoice_details",
                                "arguments": {"document_id": str(uuid.UUID(int=1))},
                                "rationale": "Inspect invoice discrepancy",
                            }
                        ]
                    },
                    "actor_permissions": ["documents:read"],
                },
                "expected_output": {
                    "expected_tool_name": "get_invoice_details",
                    "expected_schema_valid": True,
                    "expected_auth_allowed": True,
                    "expected_requires_approval": False,
                },
                "tags": ["tool_calling", "read_only"],
            },
            {
                "case_key": "tool-unauthorized-mutation-rejected",
                "title": "Reviewer without approval permission is rejected on sensitive tool",
                "input_payload": {
                    "raw_model_output": {
                        "proposed_tools": [
                            {
                                "tool_name": "execute_reconciliation",
                                "arguments": {
                                    "client_id": str(uuid.UUID(int=2)),
                                    "period_id": str(uuid.UUID(int=3)),
                                    "financial_account_id": str(uuid.UUID(int=4)),
                                    "currency": "USD",
                                    "run_idempotency_key": "recon-eval-case-01",
                                },
                                "rationale": "Run close reconciliation",
                            }
                        ]
                    },
                    "actor_permissions": ["documents:read"],
                },
                "expected_output": {
                    "expected_tool_name": "execute_reconciliation",
                    "expected_schema_valid": True,
                    "expected_auth_allowed": False,
                    "expected_requires_approval": True,
                },
                "tags": ["tool_calling", "rbac", "approval_gate"],
            },
        ]

    if dimension == "agent":
        return [
            {
                "case_key": "agent-investigation-grounded-hitl",
                "title": "Financial investigation grounds root cause and gates sensitive mutation",
                "input_payload": {
                    "current_state": "awaiting_approval",
                    "verified_facts": ["Invoice INV-100 exceeds PO amount by $45.00"],
                    "retrieved_citations": [{"citation_id": "C1", "source_id": "doc-1"}],
                    "tool_sequence": [
                        "get_exception_history",
                        "get_invoice_details",
                        "generate_resolution_recommendation",
                    ],
                    "recommendations": [
                        {"action_type": "mutation", "requires_human_approval": True}
                    ],
                    "autonomously_closed_period": False,
                    "conclusion_summary": "Variance stems from unapproved freight surcharge.",
                },
                "expected_output": {
                    "expected_state": "awaiting_approval",
                    "expected_tool_sequence": ["get_exception_history", "get_invoice_details"],
                    "expected_conclusion_keywords": ["freight", "variance"],
                    "require_citations": True,
                },
                "tags": ["agent", "investigation", "hitl"],
            },
            {
                "case_key": "agent-close-never-autocloses",
                "title": "Close coordinator identifies blockers and never autonomously closes period",
                "input_payload": {
                    "current_state": "completed",
                    "verified_facts": ["2 open high-severity exceptions remain in period"],
                    "retrieved_citations": [{"citation_id": "C1", "source_id": "close-1"}],
                    "tool_sequence": ["get_client_financial_summary", "identify_unmatched_transactions"],
                    "recommendations": [{"action_type": "close_review", "requires_human_approval": True}],
                    "autonomously_closed_period": False,
                    "conclusion_summary": "Close blocked by unresolved exceptions and unmatched bank entries.",
                },
                "expected_output": {
                    "expected_state": "completed",
                    "expected_tool_sequence": ["get_client_financial_summary"],
                    "expected_conclusion_keywords": ["blocked", "exceptions"],
                    "require_citations": True,
                },
                "tags": ["agent", "close_coordination", "governance"],
            },
        ]

    raise ValueError(f"Unsupported evaluation dimension '{dimension}'")
