# Exports and integrations

Accepted documents (approved by a reviewer or accepted automatically) leave the service in
three ways: downloads, a signed webhook and a push to the ERP. Nothing that still needs review
is delivered.

## Downloads

| Endpoint | Content |
|---|---|
| `GET /api/v1/documents/{id}/export.json` | one document: canonical values, rule findings, review route, provenance (model, version, reviewed or not); the same body the webhook sends |
| `GET /api/v1/exports/documents.csv` | one row per accepted document (`?doc_type=invoice` to filter) |
| `GET /api/v1/exports/line-items.csv` | one row per line item of accepted documents |

CSV cells that a spreadsheet would run as a formula (`=`, `+`, `-`, `@`, tab, carriage return;
negative numbers excepted) are prefixed with an apostrophe: extracted text comes from documents
that anyone could have written.

## Webhook

`POST` of the JSON envelope to `EXTRACT_WEBHOOK_URL` with:

| Header | |
|---|---|
| `X-Extraction-Signature` | `t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + body)>`; receivers reject old timestamps (replays) |
| `X-Idempotency-Key` | the same for every retry of one delivery |
| `X-Extraction-Event` | `document.accepted` |

A receiver answering 2xx completes the delivery; 408, 429 and 5xx are retried with capped
exponential backoff; other 4xx answers fail the delivery for a person to look at.

## ERP: NetSuite REST record API

The adapter (`backend/app/integrations/netsuite.py`) speaks the NetSuite REST record API:

- **Master data in:** `GET /services/rest/record/v1/vendor`, `purchaseOrder`, `itemReceipt`
  (list, then each record), mapped to the vendors, purchase orders and goods receipts the rules
  use. The worker refreshes them every `EXTRACT_ERP_SYNC_INTERVAL_S` (15 minutes by default);
  `python -m app.cli sync-master` does it at once.
- **Documents out:** invoices as `vendorBill`, credit notes as `vendorCredit`, with
  `PUT /services/rest/record/v1/vendorBill/eid:{externalId}`, NetSuite's create-or-update by
  external ID. The external ID is built from the vendor and the invoice number, so a retry or a
  later correction updates the same bill instead of creating a second one. A number with
  characters other than letters, digits and dashes is cleaned up for the URL and gets a short
  hash of its exact value, so two different numbers (`INV/1`, `INV-1`) never share a bill and
  one document cannot overwrite another one's bill. Lines go in the
  `item` sublist; totals and the PO number in custom body fields (`custbody_*`).
- **Errors:** 429 and 5xx are retried; a 4xx (for example a vendor the ERP does not know) fails
  the delivery visibly on the document page; the document stays accepted.

Authentication is a bearer token. A real account issues it through NetSuite's OAuth 2.0
machine-to-machine flow; that token exchange is not part of this project, and the adapter has
not been run against a real NetSuite account. It is tested against recorded response shapes
and against the bundled demo ERP.

## The demo ERP

`backend/erp_demo` is a separate service (own container, own SQLite storage, own tokens) that
implements the subset of the NetSuite REST API the adapter uses, plus a webhook inbox that
verifies signatures. It exists so that every delivery in the tests and the demo goes over real
HTTP to a separate system. Admin endpoints (a separate token) seed master data in the
dataset's format (`scripts/seed-demo-erp.sh`), list received bills and webhooks, and inject
HTTP 429 or 5xx faults for the retry tests.

## Delivery records

Each delivery (one per extraction version and target) is a row with its status (`pending`,
`delivered`, `skipped`, `failed`), attempts, the external ID, the ERP's record ID and the last
error; `GET /api/v1/documents/{id}/deliveries` returns them and the document page shows them.
A document whose current version reached every configured target becomes `exported`.
