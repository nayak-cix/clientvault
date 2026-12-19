"""ReconciliationAgent: investigates unmatched transactions, variance, and HITL-gated reconciliation runs."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.exceptions import ValidationError

from .base import AgentRuntimeContext, AgentStepResult, BaseFinancialAgent


class ReconciliationAgent(BaseFinancialAgent):
    agent_name = "ReconciliationAgent"
    workflow_type = "reconciliation_investigation"
    prompt_version = "p3-recon-v1"

    def run_stage(
        self,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
    ) -> AgentStepResult:
        if rctx.client_id is None:
            raise ValidationError("client_id is required for ReconciliationAgent")

        if stage == "gathering_evidence":
            exec_ids: list[str] = []
            facts: list[str] = []

            hist_out = self.invoke_tool(
                rctx,
                tool_name="get_historical_reconciliation_records",
                arguments={
                    "client_id": str(rctx.client_id),
                    **({"period_id": str(rctx.period_id)} if rctx.period_id else {}),
                    "limit": 10,
                },
            )
            exec_ids.append(str(hist_out.execution_id))
            runs = list(hist_out.output.get("runs") or [])
            facts.append(f"Retrieved {len(runs)} historical reconciliation runs.")

            unmatched_data: dict[str, Any] = {}
            if rctx.period_id is not None:
                unm_out = self.invoke_tool(
                    rctx,
                    tool_name="identify_unmatched_transactions",
                    arguments={
                        "client_id": str(rctx.client_id),
                        "period_id": str(rctx.period_id),
                        "max_date_lag_days": int(
                            rctx.input_parameters.get("max_date_lag_days", 5)
                        ),
                    },
                )
                exec_ids.append(str(unm_out.execution_id))
                unmatched_data = unm_out.output
                facts.append(
                    f"Identified {len(unmatched_data.get('unmatched_transaction_ids', []))} unmatched transactions and {len(unmatched_data.get('candidate_suggestions', []))} candidate matches."
                )

            discrepancy_data: dict[str, Any] = {}
            if rctx.reconciliation_run_id is not None:
                disc_out = self.invoke_tool(
                    rctx,
                    tool_name="get_discrepancy_details",
                    arguments={"reconciliation_run_id": str(rctx.reconciliation_run_id)},
                )
                exec_ids.append(str(disc_out.execution_id))
                discrepancy_data = disc_out.output
                facts.append(
                    f"Run {rctx.reconciliation_run_id} has {len(discrepancy_data.get('discrepancy_matches', []))} discrepant matches and {len(discrepancy_data.get('linked_exceptions', []))} linked exceptions."
                )

            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                evidence_updates={
                    "historical_reconciliations": hist_out.output,
                    "unmatched_analysis": unmatched_data,
                    "discrepancy_details": discrepancy_data,
                },
                verified_facts=facts,
                output_summary={
                    "unmatched_count": len(
                        unmatched_data.get("unmatched_transaction_ids", [])
                    ),
                    "candidate_count": len(
                        unmatched_data.get("candidate_suggestions", [])
                    ),
                },
            )

        if stage == "retrieving_knowledge":
            rag_out = self.invoke_tool(
                rctx,
                tool_name="retrieve_financial_knowledge",
                arguments={
                    "query": str(
                        rctx.input_parameters.get(
                            "query_hint",
                            "reconciliation variance threshold unmatched transaction policy",
                        )
                    ),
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
            unmatched = evidence_bundle.get("unmatched_analysis") or {}
            disc = evidence_bundle.get("discrepancy_details") or {}
            candidates = list(unmatched.get("candidate_suggestions") or [])
            facts = [
                f"Candidate match tx={c.get('source_transaction_id')} -> ledger={c.get('ledger_entry_id')} ({c.get('match_kind')}, score={c.get('total_score')})"
                for c in candidates[:10]
            ]
            ctx_json = json.dumps(
                {
                    "unmatched": unmatched,
                    "discrepancy": disc,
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
                task="reconciliation_discrepancy_analysis",
                system_instruction=(
                    "Explain probable causes for unmatched transactions or reconciliation variances using only provided evidence."
                ),
                untrusted_context_text=ctx_json,
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                verified_facts=facts,
                model_hypotheses=llm_hyps,
                injection_signals=signals,
                model_provider=provider_name,
                model_name=model_name,
                prompt_version=self.prompt_version if provider_name else None,
                token_usage=usage,
                output_summary={"candidates_evaluated": len(candidates)},
            )

        if stage == "recommending":
            exec_ids: list[str] = []
            pending_appr_id: uuid.UUID | None = None
            unmatched = evidence_bundle.get("unmatched_analysis") or {}
            recs = [
                {
                    "action_type": "review_candidate_matches",
                    "advisory_only": True,
                    "requires_human_approval": True,
                    "candidate_count": len(unmatched.get("candidate_suggestions") or []),
                    "unmatched_count": len(
                        unmatched.get("unmatched_transaction_ids") or []
                    ),
                }
            ]

            proposed_run = rctx.input_parameters.get("proposed_reconciliation_run")
            if isinstance(proposed_run, dict) and rctx.period_id is not None:
                gate_out = self.invoke_tool(
                    rctx,
                    tool_name="execute_reconciliation",
                    arguments={
                        "client_id": str(rctx.client_id),
                        "period_id": str(rctx.period_id),
                        "financial_account_id": str(proposed_run["financial_account_id"]),
                        "currency": str(proposed_run["currency"]),
                        "total_source_amount": str(proposed_run.get("total_source_amount", "0.0000")),
                        "total_ledger_amount": str(proposed_run.get("total_ledger_amount", "0.0000")),
                        "run_idempotency_key": str(
                            proposed_run.get("run_idempotency_key")
                            or f"agwf-recon-{rctx.workflow_run_id}"
                        ),
                    },
                    rationale="ReconciliationAgent proposed new reconciliation run pending human approval",
                )
                exec_ids.append(str(gate_out.execution_id))
                pending_appr_id = gate_out.approval_request_id

            if pending_appr_id is None:
                target_id = rctx.reconciliation_run_id or rctx.client_id
                target_type = "reconciliation_run" if rctx.reconciliation_run_id else "client"
                rec_wf = self.invoke_tool(
                    rctx,
                    tool_name="record_workflow_execution_results",
                    arguments={
                        "entity_type": target_type,
                        "entity_id": str(target_id),
                        "summary": f"ReconciliationAgent completed discrepancy analysis ({len(recs)} recommendations).",
                        "outcome_status": "completed",
                    },
                )
                exec_ids.append(str(rec_wf.execution_id))

            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                recommendations=recs,
                pending_approval_request_id=pending_appr_id,
                output_summary={
                    "awaiting_approval": pending_appr_id is not None,
                    "recommendations_count": len(recs),
                },
            )

        raise ValidationError(f"Unsupported agent stage '{stage}'")
