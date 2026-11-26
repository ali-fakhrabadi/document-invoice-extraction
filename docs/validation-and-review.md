# Validation and review

After extraction every document is checked by deterministic rules and then either accepted
automatically or sent to a person. Nothing is accepted because the model sounded sure.

## Rules (`backend/app/validation/rules.py`)

| Code | What it catches |
|---|---|
| `line_amount_mismatch` | a line's quantity × unit price is not its amount (> 0.01) |
| `line_items_sum_mismatch` | the lines do not add up to the subtotal (or, on receipts with VAT-inclusive prices, to the total) |
| `tax_amount_mismatch` | a tax line's base × rate is not its amount (> 0.02) |
| `tax_total_mismatch` | the tax lines do not add up to the tax total |
| `total_mismatch` | subtotal + tax is not the total; claim items do not add up to the total claimed |
| `unknown_tax_rate` | a VAT rate the vendor's country does not have |
| `due_before_issue` | the due date is before the invoice date |
| `missing_vendor_tax_id` | no vendor VAT ID on a UK, Irish or German invoice |
| `invalid_vendor_tax_id` | the VAT ID fails its checksum (UK mod 97, German ISO 7064, Irish mod 23) |
| `invalid_iban` | the IBAN fails ISO 13616 mod 97 |
| `unknown_vendor` | the vendor is not in the vendor master (by VAT ID, else by name) |
| `iban_differs_from_master` | a valid IBAN that is not the vendor's account on file (a classic payment-fraud signal) |
| `vendor_is_own_company` | the "vendor" VAT ID is one of the buyer's own companies: vendor and customer swapped |
| `duplicate_invoice` | the same vendor and invoice number arrived before (another file, e.g. a rescan) |
| `po_not_found`, `po_price_mismatch`, `po_quantity_mismatch` | two-way match against the purchase order (price more than 1 % above the PO) and three-way against the goods receipt (more billed than received) |
| `missing_signature` | a claim form whose declaration is not signed |

The definitions are a contract shared with the dataset generator, which has its own
implementation (`evals/datasetgen/rules.py`). `evals/tests/test_rules_contract.py` runs the
service's rules on the printed values of all 200 labelled documents; both implementations
agree on every one. `vendor_is_own_company` is the one code the dataset does not seed.

## Master data

The rules check against master data the ERP owns: vendors (VAT ID, IBAN, country), purchase
orders, goods receipts and the buyer's own companies. `PUT /api/v1/master-data` (admin)
replaces each kind sent; the evaluation loads the dataset's master data the same way
(`run_extraction.py --master`). The ERP adapter of phase 5 fills it from the demo ERP.

## The decision (`backend/app/validation/routing.py`)

A document is accepted automatically only when its type is supported, every required field
has a value, no rule found anything, and every critical value was found on the page with a
confidence at or above `EXTRACT_REVIEW_THRESHOLD`. The confidence combines grounding (the value
is printed on the page) and the OCR confidence of that line. The reasons (`rule:...`,
`missing:...`, `low_confidence:...`, `unsupported_type`) are stored with the extraction and
shown in the review queue. The threshold is chosen on the dev split with `evals/calibrate.py`.

## Review

| Endpoint | Role | |
|---|---|---|
| `GET /api/v1/review/queue` | viewer | documents waiting for a person, oldest first, with reasons and findings |
| `POST /api/v1/documents/{id}/review` | reviewer | `approve` with corrected values (the rules run again; a new extraction version `provider=review`), or `reject` with a note |
| `GET /api/v1/documents/{id}/corrections` | viewer | every value a person changed: what the model said, what the person decided |

Approvals and rejections are in the audit trail. Corrections are kept per field, so the
error rate of the model can be measured on real traffic and fed back.
