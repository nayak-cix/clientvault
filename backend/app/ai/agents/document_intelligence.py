"""DocumentIntelligenceAgent: coordinates extraction, validation, policy cross-check, and review flagging."""

from __future__ import annotations

import json
from typing import Any

from app.core.exceptions import ValidationError

from .base import AgentRuntimeContext, AgentStepResult, BaseFinancialAgent


class DocumentIntelligenceAgent(BaseFinancialAgent):
    agent_name = "DocumentIntelligenceAgent"
    workflow_type = "document_intelligence"
    prompt_version = "p3-doc-intel-v1"

    def run_stage(
        self,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
    ) -> AgentStepResult:
        if rctx.document_id is None:
            raise ValidationError("document_id is required for DocumentIntelligenceAgent")

        if stage == "gathering_evidence":
            exec_ids: list[str] = []
            facts: list[str] = []

            meta_out = self.invoke_tool(
                rctx,
                tool_name="get_document_metadata",
                arguments={"document_id": str(rctx.document_id)},
            )
            exec_ids.append(str(meta_out.execution_id))
            doc_info = meta_out.output.get("document") or {}
            facts.append(
                f"Document '{doc_info.get('original_filename')}' ({doc_info.get('mime_type')}) status={doc_info.get('processing_status')}."
            )

            ext_out = self.invoke_tool(
                rctx,
                tool_name="extract_document_information",
                arguments={
                    "document_id": str(rctx.document_id),
                    "execute_synchronously": True,
                },
            )
            exec_ids.append(str(ext_out.execution_id))
            run_id = ext_out.output.get("extraction_run_id")
            val_data: dict[str, Any] = {}
            inv_data: dict[str, Any] = {}
            if run_id:
                val_out = self.invoke_tool(
                    rctx,
                    tool_name="validate_extracted_financial_fields",
                    arguments={"extraction_run_id": str(run_id)},
                )
                exec_ids.append(str(val_out.execution_id))
                val_data = val_out.output
                facts.append(
                    f"Extraction run {run_id}: validation_passed={val_data.get('validation_passed')}, status={val_data.get('status')}, findings={len(val_data.get('findings') or [])}."
                )

                inv_out = self.invoke_tool(
                    rctx,
                    tool_name="get_invoice_details",
                    arguments={"extraction_run_id": str(run_id)},
                )
                exec_ids.append(str(inv_out.execution_id))
                inv_data = inv_out.output

            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                evidence_updates={
                    "document_metadata": meta_out.output,
                    "extraction_job": ext_out.output,
                    "validation_result": val_data,
                    "invoice_details": inv_data,
                },
                verified_facts=facts,
                output_summary={
                    "extraction_run_id": run_id,
                    "validation_passed": val_data.get("validation_passed"),
                },
            )

        if stage == "retrieving_knowledge":
            inv_payload = (evidence_bundle.get("invoice_details") or {}).get(
                "effective_payload"
            ) or {}
            counterparty = inv_payload.get("counterparty_name") or inv_payload.get(
                "merchant"
            ) or ""
            inv_no = inv_payload.get("invoice_number") or ""
            query = (
                f"accounting policy invoice validation {counterparty} {inv_no}"
            ).strip()
            rag_out = self.invoke_tool(
                rctx,
                tool_name="retrieve_financial_knowledge",
                arguments={
                    "query": query,
                    "top_k": 5,
                    **({"client_id": str(rctx.client_id)} if rctx.client_id else {}),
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
            exec_ids: list[str] = []
            facts: list[str] = []
            val_res = evidence_bundle.get("validation_result") or {}
            inv_payload = (evidence_bundle.get("invoice_details") or {}).get(
                "effective_payload"
            ) or {}
            counterparty = inv_payload.get("counterparty_name") or inv_payload.get(
                "merchant"
            )

            vendor_info: dict[str, Any] | None = None
            if counterparty and rctx.client_id is not None:
                v_out = self.invoke_tool(
                    rctx,
                    tool_name="get_vendor_information",
                    arguments={
                        "client_id": str(rctx.client_id),
                        "vendor_name": str(counterparty),
                    },
                )
                exec_ids.append(str(v_out.execution_id))
                vendor_info = v_out.output
                facts.append(
                    f"Vendor '{counterparty}' cross-reference: {vendor_info.get('transaction_count', 0)} historical transactions."
                )

            findings = list(val_res.get("findings") or [])
            for f in findings:
                facts.append(
                    f"Validation [{f.get('severity')}] {f.get('code')}: {f.get('message')}"
                )

            ctx_json = json.dumps(
                {
                    "validation": val_res,
                    "vendor_cross_ref": vendor_info,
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
                task="document_intelligence_review",
                system_instruction=(
                    "Highlight missing/inconsistent extracted fields and vendor cross-reference observations strictly from provided evidence."
                ),
                untrusted_context_text=ctx_json,
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=exec_ids,
                evidence_updates={"vendor_cross_reference": vendor_info},
                verified_facts=facts,
                model_hypotheses=llm_hyps,
                injection_signals=signals,
                model_provider=provider_name,
                model_name=model_name,
                prompt_version=self.prompt_version if provider_name else None,
                token_usage=usage,
                output_summary={"validation_findings": len(findings)},
            )

        if stage == "recommending":
            val_res = evidence_bundle.get("validation_result") or {}
            passed = bool(val_res.get("validation_passed"))
            recs = [
                {
                    "action_type": "human_extraction_review",
                    "advisory_only": True,
                    "requires_human_approval": True,
                    "validation_passed": passed,
                    "rationale": (
                        "Extraction passed deterministic checks; submit for SoD human review decision."
                        if passed
                        else "Extraction failed deterministic validation; human correction required prior to approval."
                    ),
                }
            ]
            rec_wf = self.invoke_tool(
                rctx,
                tool_name="record_workflow_execution_results",
                arguments={
                    "entity_type": "client",
                    "entity_id": str(rctx.client_id),
                    "summary": f"DocumentIntelligenceAgent analyzed document {rctx.document_id} (validation_passed={passed}).",
                    "outcome_status": "awaiting_review",
                },
            )
            return AgentStepResult(
                agent_name=self.agent_name,
                stage=stage,
                tool_execution_ids=[str(rec_wf.execution_id)],
                recommendations=recs,
                output_summary={"validation_passed": passed, "requires_human_review": True},
            )

        raise ValidationError(f"Unsupported agent stage '{stage}'")
