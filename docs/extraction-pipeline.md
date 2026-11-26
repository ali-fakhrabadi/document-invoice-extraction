# Extraction pipeline

Every uploaded document goes through three worker jobs. Each is retried on its own, so a model
timeout never repeats OCR.

```mermaid
flowchart LR
  up[Upload<br/>type by content, SHA-256] --> i[inspect<br/>pages, text layer]
  i --> r[read_text<br/>text layer or OCR<br/>page images]
  r --> x[extract<br/>classify, model,<br/>normalise, evidence]
  x --> st[(extraction run<br/>stored, versioned)]
  subgraph sandbox[child process: memory, CPU and time limits]
    i
    r
  end
```

## 1. Reading the text (`app/extraction/text.py`, `ocr.py`, `layout.py`)

- **Born-digital pages** (at least 20 characters in the PDF text layer): words and positions from
  the text layer (pdfplumber).
- **Scans, faxes, photos, images:** Tesseract 5 (`eng+deu`, `--psm 6`) on a 300 dpi rendering,
  after preprocessing:
  - *Photos* (a page on a darker background): crop to the paper, enlarge narrow crops (till
    receipts), paint the background left at the edges white.
  - *Scans:* erase thin table rules, detected on the original image in both directions (they
    made Tesseract drop whole table rows).
  - *Both:* remove skew (projection profile over ±7° on the central part of the page), stretch
    the contrast. Thresholds are relative to the measured paper brightness.
- Words from either source are grouped into lines by their vertical centre and joined with
  spaces proportional to the gap, so table rows stay rows. Every line keeps its box (fractions
  of the page) and its OCR confidence; they become the evidence shown to reviewers.
- A PNG preview of every page is written for the review screen and for models that read
  images. The API serves these previews; it never renders an uploaded file itself.

Tuned on the dev split only, with `evals/ocr_amounts.py` (does the OCR text of the first page
contain the labelled line amounts and totals?). The result on the dev split is in the progress
log; the benchmark in phase 6 also measures the character error rate against `page_text.jsonl`.

## 2. Classification (`classify.py`)

Phrase scores per type (`Invoice` / `Rechnung`, `Credit Note` / `Gutschrift`, `Receipt` / `Bon`,
`Purchase Order` / `Bestellung`, `Claim Form`, `Delivery Note` / `Lieferschein`,
`Payment reminder` / `Zahlungserinnerung`); phrases in the first lines count double. `other`
and unclear documents are not sent to a model.

## 3. Schemas as configuration (`schema.py`, `schemas/*.json`)

One JSON file per document type lists its fields (type, description, critical or not) and
tables. From it the service builds the JSON Schema for the model (all properties required and
nullable, no extra properties: the form OpenAI's strict mode and Ollama's grammar need), the
field list in the prompt and the normaliser. The insurance claim form is a schema file, not code.

## 4. The model (`providers/`, `prompt.py`, `pipeline.py`)

| Provider | Structured output | Input |
|---|---|---|
| `ollama` (default) | JSON Schema as `format` (constrained decoding) | OCR / text-layer lines |
| `anthropic` | one tool with the schema as `input_schema`, `tool_choice` forced | the PDF as a `document` block (born-digital) or page images, plus the text |
| `openai` | `response_format` `json_schema` with `strict: true` | page images plus the text |
| `fixture` | none: a regex baseline | the text |

- The document text is fenced between `<<<DOCUMENT` and `DOCUMENT>>>` and the system prompt says
  it is data whose instructions must never be followed.
- The date order hint comes from the document (US dollar documents are month first).
- Documents that do not fit the context budget (`EXTRACT_LLM_MAX_INPUT_TOKENS`, 4,200 estimated
  tokens next to an 8,192-token context) are read in chunks: header fields and totals from the
  first and last page, then the line items page group by page group.
- Transient failures (timeouts, 429, 5xx) are retried; an answer that is not valid JSON is asked
  for once more with the error; anything else fails the job, which the queue retries with
  backoff.
- Token counts and model time are stored with every run; cost is computed when prices are
  configured (`EXTRACT_LLM_PRICE_INPUT_PER_MTOK`, `..._OUTPUT_PER_MTOK`).

## 5. Normalisation and evidence (`normalize.py`, `grounding.py`)

Answers become canonical values: ISO dates (day/month order from the document), amounts with
two decimals from any printed form (`1.234,56 €`, `£1,234.56`, `(5.00)`), compact VAT IDs and
IBANs. Each value is then looked up in the page text: the same amount in any form, the same
date in any format, the identifier ignoring separators (also across two lines), or closely
matching text. The evidence (page, line, box, OCR confidence) and a provisional confidence are
stored per field and per table cell. A value that is not on the page gets confidence 0.2: it
came from an OCR error or the model made it up. Phase 4 turns these signals and the validation
rules into the review decision.

## API

| Endpoint | Role | |
|---|---|---|
| `GET /api/v1/documents/{id}/text` | viewer | page lines with boxes and OCR confidence |
| `GET /api/v1/documents/{id}/pages/{n}/image` | viewer | PNG preview of a page |
| `GET /api/v1/documents/{id}/extraction` | viewer | newest run: values, evidence, model, tokens, timing |
| `POST /api/v1/documents/{id}/extract` | admin | run the extraction again; earlier runs are kept |
