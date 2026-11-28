# Limitations

Known limits of this version, stated plainly. Security limits are listed in
[security.md](security.md#known-limits-accepted-for-a-lab-deployment-listed-so-nobody-assumes-otherwise).

## Scope

- Five document types (invoice, credit note, receipt, purchase order, insurance claim form),
  each a JSON schema; a new type needs a schema and title phrases for the classifier
  (`backend/app/extraction/classify.py`).
- Print only: no handwriting beyond what Tesseract reads, no signatures checked beyond "signed
  or not".
- Line items are read from ordinary tables; complex nested layouts or tables that continue
  without headers across many pages are not handled specially.
- No e-invoicing formats (XRechnung, ZUGFeRD, Peppol UBL). Those carry structured data already
  and would skip OCR and the model; they are not implemented.
- One company group (single tenant): every signed-in user sees every document.
- No real ERP account was used. The NetSuite adapter is tested against a demo ERP that follows
  the record API's shape, with bearer-token authentication only (no OAuth 2.0 flow).
- No fine-tuning or training: a general model with a schema and a prompt.

## Extraction quality

- Measured on 159 synthetic test documents (British, Irish, US and German), rendered and
  degraded by the project's own generator. Real documents (other layouts, languages, stamps,
  handwriting, poor photos) will score differently. See [benchmark.md](benchmark.md).
- The largest error is the model swapping the parties (taking the customer's name or VAT ID as
  the vendor's) on invoices with an address window or the vendor only in the footer, and on
  purchase orders. The swapped-party checks send these documents to review; they cost reviewer
  time, not wrong data.
- Receipt payment details (card or cash, last four digits) are often missed on photos; they are
  not critical fields, so a receipt can be accepted with them wrong.
- A receipt without a tax total is acceptable (small receipts may print none), so a missed tax
  total on a receipt is not caught (`doc-076` in the benchmark).
- The rule for a single tax line without a base checks it against the whole subtotal; where only
  part of the subtotal is taxed at that rate, it raises a false alarm (three in the benchmark).
- Only `llama3.1:8b` on CPU was measured. The Claude and OpenAI providers are implemented and
  contract-tested with recorded answers, but **NOT RUN** on the benchmark; no vision model was
  used, so the model only sees the text OCR produced.
- OCR quality on fax and phone-photo pages is the main limit for those channels (character error
  rate 26 to 29 %, see the benchmark).

## Evidence highlighting

- A text value (a name, an address) that is found across up to four consecutive lines is
  located at the **first** of those lines. When the value is on the third or fourth line, the
  highlight marks the line above it; the screenshots show this on `doc-176`, where the vendor
  name the model returned is highlighted on the heading instead of the "Bill to" block. The
  field's confidence also comes from that first line's OCR confidence. Narrowing the match to
  the lines that hold the value would change confidence on OCR documents, and so the review
  decision, after the test split was run; it is left for a version that is measured again.
- Addresses printed over several lines and returned by the model as one line with commas are
  often marked "not on page", although they are there.

## Performance

- On the CPU-only lab hosts a document takes about 99 s at the median and up to about 280 s
  (p95), almost all of it in the model; the shared model server serves one request at a time.
  This suits a small accounts-payable team or a pilot, not hundreds of documents an hour. A
  GPU, a smaller model or a hosted model changes this.
- The API container reaches its limit at one CPU under the load test; two CPUs
  (`API_CPUS=2`) met every threshold ([testing.md](testing.md)).

## Operations

- Single-host Docker Compose, no Kubernetes or high availability; the model runs on a second
  host.
- No TLS on the lab deployment (private LAN, no domain).
- Logs are structured JSON to stdout; there is no metrics endpoint or dashboard.
- Backups of PostgreSQL and the stored files are not automated by this project.
