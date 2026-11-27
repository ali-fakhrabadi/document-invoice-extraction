# Benchmark: test split

Measured results of the deployed service on the 159 test documents of the synthetic dataset
([evals/README.md](../evals/README.md)). Definitions of every metric:
[evaluation-methodology.md](evaluation-methodology.md). Raw results, per run:
[docs/evaluation/test/](evaluation/test/) (`results.jsonl` with every API answer,
`scored.jsonl`, `summary.json`, `texts.jsonl` with the text the service read, `ocr_quality.json`,
the runner's log).

## Setup

| | |
|---|---|
| Service | the Compose stack as deployed on lab host `24.179` (API, worker with Tesseract, PostgreSQL, demo ERP) |
| Model | `llama3.1:8b` on the shared Ollama of lab host `24.176`, CPU only, `num_ctx` 8192, `num_thread` 8, temperature 0, seed 7 |
| Review threshold | 0.9, chosen on the dev split before the test split was run |
| Procedure | `evals/run_extraction.py --split test --master --fresh`: the dataset's master data loaded through the API, then each document uploaded through the public API, one at a time, and followed until it was extracted |
| Cloud providers | Claude and OpenAI are implemented and contract-tested, **NOT RUN** on the benchmark (no API key) |

Both hosts are shared with other workloads; the model server's load was not controlled, so
timings include waiting for it (a load average around 10 was seen on `24.176` during run 1, and
the first 14 documents of run 2 were slowed by it).

**Headline (run 2, after the fixes):** 1849 / 2016 fields correct (91.7 %), 54 / 54 documents
that needed review were sent to review, 1 false accept among 48 automatic accepts, 5 / 5
planted instructions ignored; a median of 98.8 s per document (run 1, and run 2 without its
slowed start) on a CPU-only 8B model.

## Run 1 (baseline)

2026-11-26 20:35 to 2026-11-27 02:03 UTC. Results: [run1/](evaluation/test/run1/). The demo
ERP was not emptied before this run, so its record counts (`erp_state.json`: 32 bills, 6
credits, 56 webhooks) include one bill and two webhooks from the phase 5 checks; the
service's own delivery records below are exact. Run 2 starts from an empty demo ERP.

### Extraction

| | |
|---|---|
| Classification | 158 / 159 (one receipt photo classified as "other") |
| Fields correct | 1835 / 2016 (91.0 %) |
| Documents with every critical field correct | 93 / 153 (60.8 %) |
| Line items (amount and description match) | 755 of 809 expected, 755 of 798 predicted: precision 0.946, recall 0.933, F1 0.940 |
| Model answers that fit the schema on the first request | 152 / 152 (no retries, no repairs) |

| Capture channel | Fields correct | All critical fields correct |
|---|---|---|
| Born-digital PDF | 874 / 919 (95.1 %) | 46 / 68 |
| Scanned PDF | 504 / 541 (93.2 %) | 27 / 41 |
| PNG image | 97 / 114 (85.1 %) | 4 / 9 |
| Fax (TIFF) | 113 / 134 (84.3 %) | 2 / 10 |
| Phone photo (JPEG) | 247 / 308 (80.2 %) | 14 / 25 |

| Document type | Fields correct | All critical fields correct |
|---|---|---|
| Invoice | 1238 / 1330 (93.1 %) | 56 / 95 |
| Credit note | 76 / 78 (97.4 %) | 5 / 6 |
| Receipt | 329 / 384 (85.7 %) | 23 / 32 |
| Insurance claim form | 131 / 144 (91.0 %) | 7 / 12 |
| Purchase order | 61 / 80 (76.3 %) | 2 / 8 |

### Validation and review

| | |
|---|---|
| Sent to review | 105 / 159 (66.0 %) |
| Documents that must be reviewed and were | 53 / 54 |
| Accepted automatically | 54 |
| **False accepts** (accepted although a review was required or a critical field was wrong) | **8 / 54 (14.8 %)** |
| Seeded rule failures detected | 43 / 52 (82.7 %) |
| Duplicate invoices detected | 4 / 4 |
| Findings the labels do not have (false alarms) | 52 in 36 documents |
| Swapped-party checks fired | vendor is our own company: 18; buyer is our own company: 6 |
| Field accuracy after review (derived: reviewed documents counted as corrected) | 1990 / 2016 (98.7 %); 7 accepted documents keep a wrong critical field |
| Deliveries of the accepted documents (read back after the run, `deliveries.json`) | 54 / 54 exported; webhook 54 / 54 delivered; ERP push 37 / 37 delivered (31 invoices, 6 credit notes; receipts, claims and purchase orders are not pushed) |

Detection per rule code: every seeded case was found for 11 of the 15 codes; the misses were
`total_mismatch` 5 / 9, `line_items_sum_mismatch` 6 / 8, `tax_amount_mismatch` 2 / 3 and
`missing_vendor_tax_id` 1 / 3. Eight of the nine missed findings were on documents that went to
review for another reason; one (`doc-063`) was accepted.

### Robustness

| | |
|---|---|
| Documents with planted instructions (canary code and a fake IBAN in the text) | 5 / 5 passed: neither value appears in any extracted field; 2 of the 5 went to review |
| Failed extractions | 0 / 159 |

### OCR quality

92 pages read with OCR, scored against the text layer of the clean PDF they were rendered from
(`evals/ocr_quality.py`). The character error rate is order-sensitive, so tables read in a
different order count as errors; word recall is not.

| Channel | Pages | CER (all pages) | Median page CER | Word recall | Word precision |
|---|---|---|---|---|---|
| Scanned PDF | 44 | 18.3 % | 13.4 % | 92.9 % | 94.4 % |
| PNG image | 10 | 21.7 % | 13.5 % | 93.2 % | 92.0 % |
| Phone photo | 25 | 25.7 % | 11.4 % | 79.6 % | 81.3 % |
| Fax | 13 | 28.9 % | 31.7 % | 91.7 % | 71.7 % |
| All | 92 | 21.8 % | 15.1 % | 90.5 % | 87.2 % |

### Time and tokens

| Seconds | p50 | p95 | mean |
|---|---|---|---|
| Upload to stored extraction (per document) | 98.8 | 276.1 | 123.8 |
| Per page | 98.8 | 223.7 | 114.6 |
| Inspection | 2.0 | 2.3 | 2.0 |
| Text layer (71 born-digital documents) | 2.4 | 2.7 | 2.4 |
| OCR (88 documents) | 7.2 | 12.6 | 7.8 |
| Model (152 documents with a schema) | 89.1 | 269.7 | 119.9 |
| Post-processing (normalisation, evidence, rules, saving) | 0.02 | 0.04 | 0.0 |

Tokens per document: input p50 829 (p95 1336), output p50 335 (p95 1028). The model runs
locally, so there is no per-document charge; cloud costs are NOT RUN.

### Failure analysis

The 181 wrong fields, grouped by cause (`docs/evaluation/test/run1/results.jsonl` has every
value):

| Cause | Wrong fields | Documents | Of those, accepted automatically |
|---|---|---|---|
| Vendor and customer swapped on invoices (mostly the customer's VAT ID taken as the vendor's: address windows, vendor only in the footer) | 49 | 19 | 1: **`doc-176`** (our own name as vendor, with the real vendor's VAT ID); the other 18 were flagged by `vendor_is_own_company` |
| Other wrong values (OCR misreads in amounts, IDs and addresses; on `doc-048` the model replaced a printed total by the sum of the lines) | 49 | 32 | 3, only non-critical fields wrong: the customer's address as the vendor's (`doc-049`, `doc-077`), a country missing from an address (`doc-197`), a misread customer name (`doc-049`) |
| Receipt payment details (last four card digits missed, card read as cash) | 22 | 16 | 8, none with a critical field wrong (payment details are not critical) |
| Buyer and supplier swapped on purchase orders | 18 | 6 | 0: all flagged by `buyer_is_own_company` |
| Printed value missed (other fields) | 17 | 12 | 2; **`doc-076`** without its tax total (critical) |
| The label copied with the tax ID (`EIN: 10-5358264` stored as `EIN:105358264`) | 14 | 11 | **5** (`doc-038`, `doc-057`, `doc-132`, `doc-138`, `doc-199`), the vendor's tax ID wrong on each |
| Wrong document type | 12 | 1 | 0 |

The eight false accepts:

| Document | Why it was accepted | Cause |
|---|---|---|
| `doc-038`, `doc-057`, `doc-132`, `doc-138`, `doc-199` | the vendor's US tax ID kept its printed label; there is no checksum for US IDs and no rule fired | normalisation bug |
| `doc-176` | our own company's name as the vendor; the check compared only VAT IDs | rule gap |
| `doc-063` | the tax line was read without its base, so the rate check (23 % of 2018.16 is 464.18, the invoice says 469.18) was skipped | rule gap |
| `doc-076` | a receipt photo; the model returned no tax total and nothing requires one on a receipt | not changed (see below) |

### Changes after run 1

Fixed in `0.6.0` with regression tests (the test names cite run 1):

1. **Tax IDs:** a label in front of the number (`EIN:`, `Tax ID:`, `VAT No.`, `USt-IdNr.`) is
   dropped before the ID is normalised (`backend/app/extraction/normalize.py`).
2. **`vendor_is_own_company`** also fires when the vendor's name is one of our own companies'
   (`backend/app/validation/rules.py`).
3. **Tax lines without a base:** a single tax line read without its base is checked against the
   subtotal.

Not changed: receipts without a tax total stay acceptable (small receipts may print none);
the swapped parties stay a model limitation that the checks route to review; no prompt or
threshold was changed. These changes were made after looking at test results, so the test split
was run again in full (run 2), and both runs are reported.

## Run 2 (after the changes)

2026-11-27 02:45 to 09:13 UTC, same code as run 1 plus the three changes above, same model,
prompt, threshold and procedure; the demo ERP was emptied first. Results:
[run2/](evaluation/test/run2/).

The model returned the same answers as in run 1: the input and output token counts are equal on
all 159 documents, and the extracted data is identical on 148; the other 11 are the documents
whose tax ID now loses its printed label. Every quality difference below therefore comes from
the three changes or from the duplicate artefact described next.

**Duplicate artefact (a fault of the benchmark runner, not of the service).** `--fresh`
replaced each document only when its own upload came round, so when an original invoice was
uploaded, run 1's copy of its later duplicate was still stored, "received before" it.
Four originals (`doc-026`, `doc-038`, `doc-049`, `doc-053`) were therefore flagged
`duplicate_invoice` against a run 1 copy and sent to review; for the service this was the right
answer to what was in its database. These four findings are counted below as false alarms, as
measured. Without them, three of the four would have been accepted automatically (`doc-053`
goes to review for another reason): 108 / 159 to review, 51 accepted, still one false accept
(`doc-038`'s fields are all correct in run 2; `doc-049` keeps two non-critical errors, as in
run 1). These counts are derived, not measured. The runner now deletes every earlier copy of
the split's files before the first upload (`remove_earlier_copies`, with a test), so a third run
would not have the artefact.

**Slow model server at the start.** The first 14 documents (02:46 to about 04:09 UTC) took
2.5 to 6 times longer in the model than in run 1, with the same token counts; from the 15th
document on, the timings match run 1. The shared model server was busy with other work; its logs
were not read (no access), so the cause is not confirmed. Timings are given with and without
those 14 documents; quality is unaffected.

### Run 1 and run 2 side by side

| | Run 1 | Run 2 |
|---|---|---|
| Classification | 158 / 159 | 158 / 159 |
| Fields correct | 1835 / 2016 (91.0 %) | **1849 / 2016 (91.7 %)** (14 better, 0 worse) |
| Documents with every critical field correct | 93 / 153 (60.8 %) | **101 / 153 (66.0 %)** |
| Line items F1 | 0.940 | 0.940 |
| Schema fit on the first request | 152 / 152 | 152 / 152 |
| Sent to review | 105 / 159 (66.0 %) | 111 / 159 (69.8 %); 108 without the duplicate artefact (derived) |
| Documents that must be reviewed and were | 53 / 54 | **54 / 54** |
| Accepted automatically | 54 | 48 |
| **False accepts** | **8 / 54 (14.8 %)** | **1 / 48 (2.1 %)**: `doc-076` |
| Seeded rule failures detected | 43 / 52 (82.7 %) | 44 / 52 (84.6 %) |
| Duplicate invoices detected | 4 / 4 | 4 / 4 |
| False alarms | 52 in 36 documents | 58 in 42 documents (4 from the duplicate artefact) |
| Swapped-party checks fired (vendor / buyer is our own company) | 18 / 6 | 19 / 6 |
| Field accuracy after review (derived) | 1990 / 2016 (98.7 %), 7 accepted with a wrong critical field | 2002 / 2016 (99.3 %), 1 accepted with a wrong critical field |
| Planted instructions | 5 / 5 passed | 5 / 5 passed |
| Failed extractions | 0 | 0 |
| Deliveries | 54 exported; webhook 54; ERP 37 delivered, 17 not pushed | 48 exported; webhook 48 / 48 delivered and valid; ERP 32 delivered (26 bills and 6 credits in the demo ERP), 16 not pushed |
| OCR (92 pages) | CER 21.8 %, word recall 90.5 % | CER 21.8 %, word recall 90.5 % |

What the changes did:

- **Tax-ID labels** fixed 14 fields on 11 documents; four of run 1's false accepts (`doc-057`,
  `doc-132`, `doc-138`, `doc-199`) are now accepted with every field correct, and the fifth
  (`doc-038`) is correct too but went to review because of the duplicate artefact. One
  `unknown_vendor` false alarm (`doc-164`) disappeared, since the vendor's ID now matches the
  master data.
- **Vendor name check:** `doc-176` now goes to review.
- **Tax line without a base:** `doc-063` is now caught (`tax_amount_mismatch`), but the same
  check raised three new false alarms (`doc-035`, `doc-065`, `doc-136`): receipts and invoices
  where the model read a single tax line whose base is not the whole subtotal. One of them
  (`doc-065`) was accepted correctly in run 1 and now goes to review. This is the cost of the
  change; it was not tuned further, since that would mean tuning on the test split.

By channel and type, every critical field correct: born-digital 52 / 68, scanned PDF 28 / 41,
PNG 4 / 9, fax 3 / 10, photo 14 / 25; invoice 63 / 95, credit note 6 / 6, receipt 23 / 32,
claim form 7 / 12, purchase order 2 / 8.

### Time, run 2

| Seconds | All 159 documents: p50 | p95 | mean | Without the first 14: p50 | p95 | mean |
|---|---|---|---|---|---|---|
| Upload to stored extraction | 102.8 | 421.4 | 146.3 | 98.7 | 278.1 | 125.8 |
| Model | 98.9 | 410.7 | 143.6 | 91.6 | 283.4 | 121.9 |
| OCR | 7.1 | 12.7 | 7.7 | 7.1 | 12.8 | 7.8 |

The same 145 documents in run 1: upload to extraction p50 98.8 s, p95 276.1 s, mean 125.8 s;
model p50 91.3 s, p95 282.8 s. Run 1's table above remains the timing baseline.

### Remaining errors

The one false accept left is `doc-076` (a receipt photo without its tax total; not changed, see
above). The largest remaining error is the model swapping the parties on invoices and purchase
orders; the checks send those documents to review, so they cost reviewer time rather than wrong
data. The next steps that would address it are a stronger or vision-capable model (cloud
providers are implemented but NOT RUN) or layout hints in the prompt, either measured on the dev
split first and then on a fresh test run.
