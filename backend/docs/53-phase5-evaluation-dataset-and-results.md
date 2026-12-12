# ClientVault Phase 5 — Evaluation Dataset & Measured Results

Implemented in [evaluation.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/evaluation.py) (`SYNTHETIC_EVAL_DATASET` and `run_synthetic_evaluation()`).

## Curated Synthetic Dataset (`5` Financial Documents, `22` Ground-Truth Fields)

No real customer financial records are used. Samples cover:
1. `eval-inv-valid-01` (`purchase_invoice`): Clean multi-field invoice with line item (`expected_validation_passed=True`).
2. `eval-inv-badmath-02` (`sales_invoice`): Intentionally inconsistent `subtotal + tax != total` (`expected_validation_passed=False`).
3. `eval-bank-valid-03` (`bank_statement`): Statement header + `TX:` ledger line verifying opening-to-closing continuity (`expected_validation_passed=True`).
4. `eval-receipt-valid-04` (`receipt`): Merchant, currency, subtotal/tax/total arithmetic (`expected_validation_passed=True`).
5. `eval-payroll-valid-05` (`payroll`): Employee reference, gross, deductions, taxes, net pay continuity (`expected_validation_passed=True`).

## Measured Deterministic Results

Executed directly via `PYTHONPATH=backend backend/.venv/bin/python -c "from app.ai.evaluation import run_synthetic_evaluation; print(run_synthetic_evaluation())"`:

- **Samples Evaluated**: `5`
- **Ground-Truth Fields**: `22`
- **True Positives / False Positives / False Negatives**: `22` / `0` / `0`
- **Field Precision**: `1.0000`
- **Field Recall**: `1.0000`
- **Field F1**: `1.0000`
- **Validation Accuracy**: `1.0000` (`5/5`)

## Honest Evaluation Scope Note

These measurements quantify the **deterministic OCR/text-stream parser and independent validation engine** on clean synthetic structured text inputs. Optical OCR (`tesseract` / `paddleocr`) accuracy on scanned noisy PDFs/images and live Ollama/LLM extraction quality were **not** benchmarked because optical OCR binaries and a running LLM inference daemon are absent in this environment.
