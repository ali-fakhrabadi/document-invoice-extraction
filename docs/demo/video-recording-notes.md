# Walkthrough video: how it was made

[`assets/demo/10-document-invoice-extraction-demo.mp4`](../../assets/demo/10-document-invoice-extraction-demo.mp4)
(78 s, 1440 × 900, H.264, no sound).

Recorded on 2026-11-28 from the lab deployment (lab host `24.179`, model llama3.1:8b on lab
host `24.176`) after test run 2. All documents are synthetic.

## What is real

- Every scene is a Playwright browser recording of the running application
  (`e2e/record_demo.py`, started by `scripts/record-demo.sh`). Nothing on screen is mocked or
  edited; the caption bar at the bottom is drawn over the page by the script.
- The invoice in the first two scenes (`doc-001`) is uploaded on camera. The script deletes the
  earlier copy first, waits off camera for the worker and the model (about 1–2 minutes), and
  refuses to continue unless the document was accepted automatically. It was.
- The other documents (`doc-176`, `doc-002`, `doc-024`) are the ones processed in test run 2;
  their fields, flags and confidences are the stored results.
- In the review scene the reviewer really corrects and approves `doc-176`, so that document is
  now approved on the lab stack. The benchmark results were saved before.

## Scenes

| # | Scene | Shows |
|---|---|---|
| — | title card | `assets/demo/cards/title.png` |
| 1 | `01-upload` | sign in, the document list, a PDF invoice uploaded |
| 2 | `02-accepted` | the extracted fields, evidence highlighted on the page, deliveries |
| 3 | `03-review` | review queue; vendor and customer swapped by the model, corrected and approved |
| 4 | `04-receipt-photo` | a phone photo of a receipt; the model read 6.25 % as 625 %, the tax check flagged it |
| 5 | `05-planted-instruction` | an instruction for the model in the small print, ignored |
| 6 | `06-exports` | JSON and CSV exports, deliveries, master data |
| — | closing card | `assets/demo/cards/end.png`, numbers from the run 2 summary |

## Editing

The scenes were joined with ffmpeg 8.0.1. The first 0.9 s of scenes 2–6 is cut: it is the
document list shown right after sign-in, before the scene's page opens. The cards fade in and
out; the scenes are not cut or sped up otherwise.

```sh
ffmpeg -loop 1 -t 4 -i cards/title.png \
  -i 01-upload.webm -ss 0.9 -i 02-accepted.webm -ss 0.9 -i 03-review.webm \
  -ss 0.9 -i 04-receipt-photo.webm -ss 0.9 -i 05-planted-instruction.webm -ss 0.9 -i 06-exports.webm \
  -loop 1 -t 5 -i cards/end.png \
  -filter_complex "[0]fps=30,format=yuv420p,setsar=1,fade=in:0:12,fade=out:st=3.6:d=0.4[v0];
    [1]fps=30,format=yuv420p,setsar=1[v1]; ... [6]fps=30,format=yuv420p,setsar=1[v6];
    [7]fps=30,format=yuv420p,setsar=1,fade=in:0:12,fade=out:st=4.5:d=0.5[v7];
    [v0][v1][v2][v3][v4][v5][v6][v7]concat=n=8:v=1:a=0[out]" \
  -map "[out]" -c:v libx264 -preset slow -crf 22 -pix_fmt yuv420p -movflags +faststart demo.mp4
```

## Recording it again

```sh
DEMO_BASE_URL=http://<host>:<web port> scripts/record-demo.sh   # scenes in e2e/out/demo
```

The stack must have processed the test split (the script looks the documents up by their
SHA-256) and have the demo users. The first attempt on 2026-11-28 stopped in scene 2: the model
host had rebooted and its model server had not come back, so the demo invoice failed with
"model endpoint unreachable". The model server was started again and the whole recording
re-run.
