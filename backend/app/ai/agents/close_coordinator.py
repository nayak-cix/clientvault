"""FinancialCloseCoordinatorAgent: monitors close blockers/dependencies; NEVER autonomously closes periods."""

from __future__ import annotations

import json
from typing import Any

from app.core.exceptions import ValidationError

from .base import AgentRuntimeContext, AgentStepResult, BaseFinancialAgent


class FinancialCloseCoordinatorAgent(BaseFinancialAgent):
    agent_name = "FinancialCloseCoordinatorAgent"
    workflow_type = "close_coordination"
    prompt_version = "p3-close-coord-v1"

    def run_stage(
        self,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
    ) -> AgentStepResult:
        if rctx.client_id is None:
            raise ValidationError("client_id is required for FinancialCloseCoordinatorAgent")

        if stage == "gathering_evidence":
            exec_ids: list[str] = []
            facts: list[str] = []

            summary_out = self.invoke_tool(
                rctx,
                tool_name="get_client_financial_summary",
                arguments={"client_id": str(rctx.client_id)},
            )
            exec_ids.append(str(summary_out.execution_id))

            recon_out = self.invoke_tool(
                rctx,
                tool_name="get_historical_reconciliation_records",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    "limit": 20,
                },
            )
            exec_ids.append(str(recon_out.execution_id))

            tx_out = self.invoke_tool(
                rctx,
                tool_name="get_transaction_records",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    "status": "imported",
                    "limit": 50,
                },
            )
            exec_ids.append(str(tx_out.execution_id))

            unmatched_out: dict[str, Any] = {}
            if rctx.period_id is not None:
                unm = self.invoke_tool(
                    rctx,
                    tool_name="identify_unmatched_transactions",
                    arguments={
                        "client_id": str(rctx.client_id),
                        "period_id": str(rctx.period_id),
                    },
                )
                exec_ids.append(str(unm.execution_id))
                unmatched_out = unm.output

            facts.append(
                f"Client open exceptions={summary_out.output.get('open_exceptions_count', 0)}, imported/unposted transactions={tx_out.output.get('total_returned', 0)}."
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                evidence_updates={
                    "client_summary": summary_out.output,
                    "reconciliations": recon_out.output,
                    "unposted_transactions": tx_out.output,
                    "unmatched_analysis": unmatched_out,
                },
                verified_facts=facts,
                output_summary={
                    "open_exceptions": summary_out.output.get("open_exceptions_count", 0),
                    "unposted_transactions": tx_out.output.get("total_returned", 0),
                },
            )

        if stage == "retrieving_knowledge":
            rag_out = self.invoke_tool(
                rctx,
                tool_name="retrieve_financial_knowledge",
                arguments={
                    "query": "period close checklist signoff procedure open exceptions blockers",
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
                output_summary={"citations_count": len(citations)},
            )

        if stage == "analyzing":
            summary = evidence_bundle.get("client_summary") or {}
            recons = (evidence_bundle.get("reconciliations") or {}).get("runs") or []
            unposted = (evidence_bundle.get("unposted_transactions") or {}).get(
                "total_returned", 0
            )
            unmatched_cnt = len(
                (evidence_bundle.get("unmatched_analysis") or {}).get(
                    "unmatched_transaction_ids", []
                )
            )
            open_exc_cnt = int(summary.get("open_exceptions_count") or 0)
            incomplete_recons = [
                r for r in recons if r.get("run_status") != "completed"
            ]

            blockers: list[dict[str, Any]] = []
            if open_exc_cnt > 0:
                blockers.append(
                    {
                        "blocker_type": "open_exceptions",
                        "count": open_exc_cnt,
                        "impact_by_currency": summary.get("open_exception_impact_by_currency") or {},
                        "impact": summary.get("total_open_exception_impact"),
                    }
                )
            if unposted > 0:
                blockers.append(
                    {"blocker_type": "unposted_transactions", "count": unposted}
                )
            if incomplete_recons:
                blockers.append(
                    {
                        "blocker_type": "incomplete_reconciliations",
                        "count": len(incomplete_recons),
                    }
                )
            if unmatched_cnt > 0:
                blockers.append(
                    {
                        "blocker_type": "unmatched_transactions",
                        "count": unmatched_cnt,
                    }
                )

            ready_for_signoff = len(blockers) == 0
            facts = [
                f"Close readiness assessment: ready_for_human_signoff={ready_for_signoff}, blockers={len(blockers)}, autonomous_period_close_permitted=False."
            ]

            ctx_json = json.dumps(
                {
                    "blockers": blockers,
                    "ready_for_human_signoff": ready_for_signoff,
                    "citations": (evidence_bundle.get("rag_retrieval") or {}).get(
                        "citations", []
                    ),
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
                task="financial_close_coordination",
                system_instruction=(
                    "Summarize close dependencies and prioritization steps. Never instruct autonomous period closure."
                ),
                untrusted_context_text=ctx_json,
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                evidence_updates={
                    "close_blockers": blockers,
                    "ready_for_human_signoff": ready_for_signoff,
                },
                verified_facts=facts,
                model_hypotheses=llm_hyps,
                injection_signals=signals,
                model_provider=provider_name,
                model_name=model_name,
                prompt_version=self.prompt_version if provider_name else None,
                token_usage=usage,
                output_summary={
                    "blockers_count": len(blockers),
                    "ready_for_human_signoff": ready_for_signoff,
                },
            )

        if stage == "recommending":
            blockers = list(evidence_bundle.get("close_blockers") or [])
            ready = bool(evidence_bundle.get("ready_for_human_signoff"))
            recs = [
                {
                    "action_type": "close_readiness_report",
                    "advisory_only": True,
                    "requires_human_approval": True,
                    "autonomous_close_blocked": True,
                    "ready_for_human_signoff": ready,
                    "blockers": blockers,
                }
            ]
            entity_type = "accounting_period" if rctx.period_id else "client"
            entity_id = rctx.period_id or rctx.client_id
            rec_wf = self.invoke_tool(
                rctx,
                tool_name="record_workflow_execution_results",
                arguments={
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "summary": (
                        f"FinancialCloseCoordinatorAgent readiness summary: ready_for_human_signoff={ready}, blockers={len(blockers)}."
                    ),
                    "outcome_status": "completed" if ready else "awaiting_review",
                },
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=[str(rec_wf.execution_id)],
                recommendations=recs,
                output_summary={
                    "ready_for_human_signoff": ready,
                    "blockers_count": len(blockers),
                    "autonomous_close_blocked": True,
                },
            )

        raise ValidationError(f"Unsupported agent stage '{stage}'")
