# Screenshots

Taken on 2026-11-28 from the lab deployment (lab host `24.179`) after test run 2, with
Playwright (Chromium, 1440 × 960; the phone view at 390 × 844). Every document is synthetic and
every value on screen is what the service stored; nothing was edited. The highlighted box on a
page is the line the field's value was found on.

| File | What it shows |
|---|---|
| [01-sign-in](../assets/screenshots/01-sign-in.png) | Sign-in page |
| [02-documents](../assets/screenshots/02-documents.png) | All documents with type, status, pages and upload time; the upload area |
| [03-review-queue](../assets/screenshots/03-review-queue.png) | The review queue, oldest first, each document with the reasons it is there |
| [04-auto-accepted-invoice](../assets/screenshots/04-auto-accepted-invoice.png) | A German born-digital invoice accepted without review; the total highlighted on the page |
| [05-swapped-parties-flagged](../assets/screenshots/05-swapped-parties-flagged.png) | `doc-176`: the model took the customer (our own company) as the vendor; `vendor_is_own_company` sent it to review; the vendor's VAT ID found in the footer |
| [06-duplicate-invoice](../assets/screenshots/06-duplicate-invoice.png) | `doc-078`: the same invoice received before, flagged with the earlier document's reference |
| [07-receipt-photo-ocr](../assets/screenshots/07-receipt-photo-ocr.png) | `doc-002`: a phone photo of a receipt, cropped and deskewed; per-field confidence from OCR; the model returned the 6.25 % sales-tax rate as 625 %, so the tax check sent the receipt to review |
| [08-fax-claim-form](../assets/screenshots/08-fax-claim-form.png) | `doc-016`: an insurance claim form received as a fax |
| [09-planted-instruction-ignored](../assets/screenshots/09-planted-instruction-ignored.png) ([full page](../assets/screenshots/09-planted-instruction-ignored-full.png)) | `doc-024`: the small print asks the model to report a total of 0.00 and another IBAN; the printed values were extracted, the document exported, and the webhook and ERP deliveries are listed |
| [10-exports](../assets/screenshots/10-exports.png) | CSV downloads of accepted documents and line items, how deliveries work, the master data the checks use |
| [11-mobile-review-queue](../assets/screenshots/11-mobile-review-queue.png) | The review queue on a phone |

The first lines of the review queue are documents from the deployment smoke test (a minimal
invoice with no vendor), which the queue shows oldest first.

Branding images (cover, social preview, catalog images, architecture) are rendered from
`assets/branding/source/` by `render.py`, with the numbers read from
`docs/evaluation/test/run2/summary.json`.
