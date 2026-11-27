// API latency under load (k6): reviewers browsing documents while documents keep arriving.
//
// Run against a throwaway stack in fixture mode (scripts/loadtest.sh), so the model does not
// bound the test and the uploads leave nothing behind:
//
//   k6 run -e BASE_URL=http://127.0.0.1:8092 -e EMAIL=rita.reviewer@ledgerline.example \
//     -e PASSWORD_FILE="$PWD/secrets/demo_password" loadtest/api.js
//
// setup() uploads SEED_DOCUMENTS generated invoices and waits until the worker has extracted
// them; then two scenarios run at the same time:
// - browse: VUS reviewers, each opening the document list, a document, its extraction, its
//   page text and the review queue, with a one-second pause (like a person clicking);
// - intake: UPLOADS_PER_MINUTE new documents (below the per-user upload limit of 60/minute).

import http from "k6/http";
import { check, fail, sleep } from "k6";
import exec from "k6/execution";

const BASE = (__ENV.BASE_URL || "http://127.0.0.1:8092").replace(/\/$/, "");
const EMAIL = __ENV.EMAIL || "rita.reviewer@ledgerline.example";
// open() resolves relative paths from this file's folder.
const PASSWORD = open(__ENV.PASSWORD_FILE || "../secrets/demo_password").trim();
const VUS = Number(__ENV.VUS || 20);
const DURATION = __ENV.DURATION || "3m";
const SEED_DOCUMENTS = Number(__ENV.SEED_DOCUMENTS || 30);
const UPLOADS_PER_MINUTE = Number(__ENV.UPLOADS_PER_MINUTE || 45);

export const options = {
  setupTimeout: "5m",
  scenarios: {
    browse: { executor: "constant-vus", vus: VUS, duration: DURATION, exec: "browse" },
    intake: {
      executor: "constant-arrival-rate",
      rate: UPLOADS_PER_MINUTE,
      timeUnit: "1m",
      duration: DURATION,
      preAllocatedVUs: 4,
      exec: "intake",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{kind:list}": ["p(95)<500"],
    "http_req_duration{kind:read}": ["p(95)<500"],
    "http_req_duration{kind:upload}": ["p(95)<1500"],
    checks: ["rate>0.99"],
  },
  summaryTrendStats: ["min", "med", "avg", "p(90)", "p(95)", "p(99)", "max", "count"],
};

function pdf(text) {
  const stream = `BT /F1 11 Tf 15 TL 56 780 Td ${text.map((l) => `(${l}) Tj T*`).join(" ")} ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
  ];
  let out = "%PDF-1.4\n";
  const offsets = [];
  objects.forEach((body, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  out += offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return out;
}

function invoice(tag) {
  return pdf([
    "Northwind Paper Supplies Ltd",
    "VAT No. GB415964828",
    `Invoice LT-${tag}`,
    "Invoice date: 02/11/2026   Due date: 02/12/2026",
    "A4 copy paper  10  24.50  245.00",
    "Total due GBP 245.00",
    "IBAN GB57 ZLIB 6402 7522 2395 79",
  ]);
}

function auth(token, kind) {
  return { headers: { Authorization: `Bearer ${token}` }, tags: { kind } };
}

function upload(token, tag) {
  const body = { file: http.file(invoice(tag), `load-${tag}.pdf`, "application/pdf") };
  const res = http.post(`${BASE}/api/v1/documents`, body, auth(token, "upload"));
  check(res, { "upload accepted": (r) => r.status === 201 });
  return res;
}

export function setup() {
  const login = http.post(
    `${BASE}/api/v1/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { "Content-Type": "application/json" }, tags: { kind: "login" } },
  );
  if (login.status !== 200) fail(`login failed: HTTP ${login.status}`);
  const token = login.json("access_token");
  const run = Date.now().toString(36);
  const ids = [];
  for (let i = 0; i < SEED_DOCUMENTS; i++) {
    ids.push(upload(token, `${run}-seed-${i}`).json("document.id"));
    sleep(1.1); // stay below the upload limit
  }
  const busy = new Set(["received", "preprocessing", "preprocessed", "extracting", "extracted"]);
  for (let wait = 0; wait < 240; wait += 2) {
    const pending = ids.filter((id) => busy.has(http.get(`${BASE}/api/v1/documents/${id}`, auth(token, "setup")).json("status")));
    if (pending.length === 0) break;
    sleep(2);
  }
  sleep(61); // a fresh upload-limit window before the intake scenario starts
  return { token, ids, run };
}

export function browse(data) {
  const id = data.ids[Math.floor(Math.random() * data.ids.length)];
  const responses = http.batch([
    ["GET", `${BASE}/api/v1/documents?limit=25`, null, auth(data.token, "list")],
    ["GET", `${BASE}/api/v1/review/queue?limit=25`, null, auth(data.token, "list")],
  ]);
  check(responses[0], { "list 200": (r) => r.status === 200 });
  check(responses[1], { "queue 200": (r) => r.status === 200 });
  for (const path of ["", "/extraction", "/text", "/deliveries"]) {
    const res = http.get(`${BASE}/api/v1/documents/${id}${path}`, auth(data.token, "read"));
    check(res, { "read 200": (r) => r.status === 200 });
  }
  sleep(1);
}

export function intake(data) {
  upload(data.token, `${data.run}-${exec.scenario.iterationInTest}`);
}
