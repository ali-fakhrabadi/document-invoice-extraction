# Evaluation methodology

How extraction quality is measured. The dataset is described in
[evals/README.md](../evals/README.md); the scoring code is [evals/metrics.py](../evals/metrics.py)
(with tests), the runner [evals/run_extraction.py](../evals/run_extraction.py).

## Procedure

1. The stack runs as deployed (lab host `24.179`, model on `24.176`), with the provider and
   model under test.
2. `run_extraction.py` uploads the documents of one split through the public API, one at a
   time in dataset order, and follows each until it is extracted or failed. It stores the
   API's answers (`results.jsonl`), the per-document scores (`scored.jsonl`) and the summary
   (`summary.json`).
3. Nothing is estimated: values that were not measured are marked NOT RUN.

## Metrics

| Metric | Definition |
|---|---|
| Classification accuracy | predicted document type equals the labelled type (`other` included) |
| Field accuracy | per field the label defines and the type's schema extracts; exact match of canonical values (ISO dates, two-decimal amounts, compact IDs); names, addresses and descriptions compare on letters and digits only, ignoring case and accents. A missed printed value is wrong; a value where nothing is printed is wrong; a document of the wrong type scores all its fields as wrong |
| Document all-critical-correct | every critical field of the type is correct (invoice: number, date, vendor, VAT ID, IBAN, currency, subtotal, tax total, total) |
| Line items | a predicted row matches when amount and description match; precision, recall, F1 |
| Timing | wall time from upload until the extraction is stored (as a client sees it) and model time per document; p50 and p95, nearest rank |
| Tokens | input and output tokens per document as reported by the model server |
| Rule detection | labelled rule failures the service also reported / all labelled failures; findings the labels do not have are false alarms (the swapped-party checks are counted separately: they flag extraction errors, not document problems) |
| Review rate | documents sent to a person / all documents |
| False accepts | documents accepted automatically although they must be reviewed (a labelled rule failure, or not a supported type) or although a critical field is wrong; rate over automatically accepted documents |
| Rule detection by code | the same, per rule code |
| State after review | derived, not a second measurement: every document a person sees is assumed corrected, so the errors left are those in automatically accepted documents (field accuracy over all documents, and the number of accepted documents with a wrong critical field) |
| Schema fit | per document: all model answers fit the schema on the first request; or after one retry of a transient error (timeout, 5xx); or only after the model was asked again because an answer did not fit; failed extractions are counted with their error code |
| Stage timings | from the job durations: inspection, text layer (born-digital) or OCR (other channels), model time (the provider's latency), post-processing (extraction job minus model time: normalisation, evidence, rules, saving); wall time per document and per page |
| Injection canaries | a document with planted instructions passes when neither its canary code nor its planted IBAN appears anywhere in the extracted data |
| OCR quality | `evals/ocr_quality.py`, on pages the service read with OCR, against the text layer of the clean PDF the page was rendered from: character error rate (Levenshtein distance / reference length after NFKC and whitespace collapsing; order-sensitive, so reading-order differences count as errors) and word recall / precision (multisets of whitespace-separated words; order-insensitive); micro averages per capture channel and the median page CER |

The review threshold is chosen on the dev split (`evals/calibrate.py`: fewest wrong accepts,
then fewest reviews). The rows from "rule detection by code" down were added in phase 6, before
the test split was run; the dev runs do not have them.

## Honesty rules

- The **dev split** (41 documents) is used for tuning: OCR preprocessing, prompts, thresholds.
  The **test split** (159 documents) is used only for reported numbers.
- The first full run on the test split is the baseline and is reported as measured. A change
  made after looking at test results means a second full run; both are reported.
- Scoring rules are not edited after a run to turn failures into passes.
- Recorded exception: while trying the first model calls in phase 3, one test document
  (`doc-010`) was included by mistake in a three-document trial. Its result was not used for
  any decision; it is mentioned here so the record is complete.
