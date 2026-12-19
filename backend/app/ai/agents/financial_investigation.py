"""FinancialInvestigationAgent: exception root-cause investigation via governed tools and RAG."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.exceptions import ValidationError

from .base import AgentRuntimeContext, AgentStepResult, BaseFinancialAgent


class FinancialInvestigationAgent(BaseFinancialAgent):
    agent_name = "FinancialInvestigationAgent"
    workflow_type = "financial_investigation"
    prompt_version = "p3-fin-inv-v1"

    def run_stage(
        self,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
    ) -> AgentStepResult:
        if rctx.client_id is None:
            raise ValidationError("client_id is required for FinancialInvestigationAgent")

        if stage == "gathering_evidence":
            exec_ids: list[str] = []
            facts: list[str] = []

            summary_out = self.invoke_tool(
                rctx,
                tool_name="get_client_financial_summary",
                arguments={"client_id": str(rctx.client_id)},
            )
            exec_ids.append(str(summary_out.execution_id))
            impact_map = summary_out.output.get("open_exception_impact_by_currency") or {}
            impact_str = (
                ", ".join(f"{cur} {amt}" for cur, amt in impact_map.items())
                if isinstance(impact_map, dict) and impact_map
                else f"{summary_out.output.get('functional_currency')} {summary_out.output.get('total_open_exception_impact') or '0.0000'}"
            )
            facts.append(
                f"Client {summary_out.output.get('legal_name')} has {summary_out.output.get('open_exceptions_count')} open exceptions (impact by currency: {impact_str})."
            )

            tx_out = self.invoke_tool(
                rctx,
                tool_name="get_transaction_records",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    "limit": 25,
                },
            )
            exec_ids.append(str(tx_out.execution_id))
            facts.append(
                f"Retrieved {tx_out.output.get('total_returned', 0)} client transactions for investigation."
            )

            recon_out = self.invoke_tool(
                rctx,
                tool_name="get_historical_reconciliation_records",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    "limit": 10,
                },
            )
            exec_ids.append(str(recon_out.execution_id))

            exc_history: dict[str, Any] | None = None
            if rctx.exception_id is not None:
                exc_out = self.invoke_tool(
                    rctx,
                    tool_name="get_exception_history",
                    arguments={"exception_id": str(rctx.exception_id)},
                )
                exec_ids.append(str(exc_out.execution_id))
                exc_history = exc_out.output
                exc_obj = exc_obj_dict = exc_history.get("exception") or {}
                facts.append(
                    f"Target exception {exc_obj_dict.get('exception_ref')} ({exc_obj_dict.get('classification')}, severity={exc_obj_dict.get('severity')}): {exc_obj_dict.get('flagged_reason')}"
                )

            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                evidence_updates={
                    "client_summary": summary_out.output,
                    "transactions": tx_out.output,
                    "historical_reconciliations": recon_out.output,
                    "exception_history": exc_history,
                },
                verified_facts=facts,
                output_summary={
                    "transactions_inspected": tx_out.output.get("total_returned", 0),
                    "reconciliation_runs_inspected": len(recon_out.output.get("runs") or []),
                },
            )

        if stage == "retrieving_knowledge":
            exc_info = (evidence_bundle.get("exception_history") or {}).get("exception") or {}
            query_text = (
                f"{exc_info.get('title', '')} {exc_info.get('flagged_reason', '')} "
                f"{rctx.input_parameters.get('query_hint', 'financial exception reconciliation policy')}"
            ).strip()
            rag_out = self.invoke_tool(
                rctx,
                tool_name="retrieve_financial_knowledge",
                arguments={
                    "query": query_text,
                    "top_k": 5,
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                },
            )
            citations = list(rag_out.output.get("citations") or [])
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=[str(rag_out.execution_id)],
                evidence_updates={"rag_retrieval": rag_out.output},
                citations=citations,
                injection_signals=list(rag_out.output.get("injection_signals") or []),
                output_summary={
                    "citations_count": len(citations),
                    "confidence_passed": rag_out.output.get("confidence_passed"),
                },
            )

        if stage == "analyzing":
            inv_out = self.invoke_tool(
                rctx,
                tool_name="create_exception_investigation",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    **({"exception_id": str(rctx.exception_id)} if rctx.exception_id else {}),
                },
            )
            det_findings = list(inv_out.output.get("deterministic_findings") or [])
            facts = [
                f"Deterministic anomaly [{f.get('category')}]: {f.get('explanation')}"
                for f in det_findings
            ]
            hyps = list(inv_out.output.get("ai_hypotheses") or [])
            ctx_json = json.dumps(
                {
                    "deterministic_findings": det_findings,
                    "citations": (evidence_bundle.get("rag_retrieval") or {}).get("citations", []),
                    "exception": (evidence_bundle.get("exception_history") or {}).get("exception"),
                },
                default=str,
            )
            (
                llm_hyps,
                signals,
                usage,
                provider_name,
                model_name,
            ) = self.synthesize_advisory_hypotheses(
                rctx,
                task="financial_exception_root_cause",
                system_instruction=(
                    "Analyze the verified deterministic findings and fenced citations to propose probable root causes."
                ),
                untrusted_context_text=ctx_json,
            )
            all_hyps = hyps + llm_hyps
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=[str(inv_out.execution_id)],
                evidence_updates={"investigation_analysis": inv_out.output},
                verified_facts=facts,
                model_hypotheses=all_hyps,
                injection_signals=signals,
                model_provider=provider_name,
                model_name=model_name,
                prompt_version=self.prompt_version if provider_name else None,
                token_usage=usage,
                output_summary={
                    "deterministic_findings_count": len(det_findings),
                    "hypotheses_count": len(all_hyps),
                },
            )

        if stage == "recommending":
            exec_ids: list[str] = []
            recs: list[dict[str, Any]] = []
            citations: list[dict[str, Any]] = []
            pending_appr_id: uuid.UUID | None = None

            if rctx.exception_id is not None:
                rec_out = self.invoke_tool(
                    rctx,
                    tool_name="generate_resolution_recommendations",
                    arguments={"exception_id": str(rctx.exception_id)},
                )
                exec_ids.append(str(rec_out.execution_id))
                recs = list(rec_out.output.get("recommended_actions") or [])
                citations = list(rec_out.output.get("retrieved_citations") or [])

                target_status = rctx.input_parameters.get("proposed_target_status")
                if target_status:
                    exc_obj = (evidence_bundle.get("exception_history") or {}).get("exception") or {}
                    ver = int(exc_obj.get("version") or 1)
                    gate_out = self.invoke_tool(
                        rctx,
                        tool_name="update_investigation_status",
                        arguments={
                            "exception_id": str(rctx.exception_id),
                            "target_status": target_status,
                            "version": ver,
                            "resolution_notes": str(
                                rctx.input_parameters.get("proposed_resolution_notes")
                                or "Agent-recommended status transition pending human review"
                            ),
                        },
                        rationale=f"FinancialInvestigationAgent proposed exception transition to '{target_status}'",
                    )
                    exec_ids.append(str(gate_out.execution_id))
                    pending_appr_id = gate_out.approval_request_id

            if pending_appr_id is None:
                entity_type = "exception" if rctx.exception_id else "client"
                entity_id = rctx.exception_id or rctx.client_id
                rec_wf = self.invoke_tool(
                    rctx,
                    tool_name="record_workflow_execution_results",
                    arguments={
                        "entity_type": entity_type,
                        "entity_id": str(entity_id),
                        "summary": f"FinancialInvestigationAgent completed investigation ({len(recs)} recommendations).",
                        "outcome_status": "completed",
                        "add_exception_note": bool(rctx.exception_id),
                    },
                )
                exec_ids.append(str(rec_wf.execution_id))

            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                recommendations=recs,
                citations=citations,
                pending_approval_request_id=pending_appr_id,
                output_summary={
                    "recommendations_count": len(recs),
                    "awaiting_approval": pending_appr_id is not None,
                },
            )

        raise ValidationError(f"Unsupported agent stage '{stage}'")
