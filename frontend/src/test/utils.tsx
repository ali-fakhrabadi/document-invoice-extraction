import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import type { DocumentDetail, DocumentSummary, Extraction, Me } from "../api";
import { App } from "../App";

export interface Call {
  key: string;
  init: RequestInit | undefined;
  url: URL;
}

type Handler = (init: RequestInit | undefined, url: URL) => Response | Promise<Response>;

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function apiError(status: number, code: string, message: string): Response {
  return json({ error: { code, message, request_id: "test" } }, status);
}

export function page<T>(items: T[]) {
  return { items, total: items.length, limit: 25, offset: 0 };
}

// Replaces fetch with a table of "METHOD /path" -> handler or JSON body. Unknown routes fail
// loudly so a test never silently depends on an endpoint it did not declare.
export function mockApi(routes: Record<string, Handler | object>) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const key = `${init?.method ?? "GET"} ${url.pathname}`;
      calls.push({ key, init, url });
      const route = routes[key];
      if (route === undefined) return apiError(404, "not_found", `No mock for ${key}`);
      return typeof route === "function" ? (route as Handler)(init, url) : json(route);
    }),
  );
  return calls;
}

export const tokens = { access_token: "access", refresh_token: "r".repeat(43), expires_in: 900 };
export const reviewerMe: Me = { id: "u1", email: "rita@ledgerline.example", full_name: "Rita Reviewer", role: "reviewer" };
export const viewerMe: Me = { ...reviewerMe, id: "u2", full_name: "Victor Viewer", role: "viewer" };

export function signedInAs(me: Me) {
  sessionStorage.setItem("extract.refresh", tokens.refresh_token);
  return { "POST /api/v1/auth/refresh": tokens, "GET /api/v1/me": me };
}

export function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

export function makeDocument(overrides: Partial<DocumentSummary> = {}): DocumentSummary {
  return {
    id: "doc-1",
    reference: "DOC-1001",
    original_filename: "invoice.pdf",
    media_type: "application/pdf",
    size_bytes: 30_000,
    sha256: "a".repeat(64),
    source: "upload",
    status: "needs_review",
    page_count: 1,
    has_text_layer: true,
    doc_type: "invoice",
    error_code: null,
    error_message: null,
    created_at: "2026-11-27T10:00:00Z",
    updated_at: "2026-11-27T10:01:00Z",
    ...overrides,
  };
}

export function makeDetail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    ...makeDocument(),
    pages: [{ page_no: 1, width_pt: 595, height_pt: 842, text_chars: 400, text_source: "text_layer" }],
    jobs: [
      { id: "j1", kind: "extract", status: "done", attempts: 1, max_attempts: 3, last_error: null,
        created_at: "2026-11-27T10:00:00Z", started_at: null, finished_at: null, duration_ms: 91_000 },
    ],
    ...overrides,
  };
}

export function makeExtraction(overrides: Partial<Extraction> = {}): Extraction {
  return {
    id: "x1",
    version: 1,
    status: "extracted",
    doc_type: "invoice",
    classification: { doc_type: "invoice", confidence: 1 },
    data: {
      invoice_number: "INV-2026-0042",
      vendor_name: "Northwind Paper Supplies Ltd",
      total: "295.00",
      line_items: [{ description: "A4 paper", quantity: "10", unit_price: "24.50", tax_rate: "20", amount: "245.00" }],
      tax_lines: [],
    },
    evidence: {
      fields: {
        invoice_number: { grounded: true, confidence: 1, evidence: { page: 1, line: 1, text: "Invoice INV-2026-0042", bbox: [0.1, 0.1, 0.5, 0.12], ocr_conf: 100, score: 1 } },
        vendor_name: { grounded: true, confidence: 0.95, evidence: null },
        total: { grounded: false, confidence: 0.2, evidence: null },
      },
      tables: {},
    },
    provider: "ollama",
    model: "llama3.1:latest",
    calls: 1,
    input_tokens: 800,
    output_tokens: 350,
    latency_ms: 91_000,
    cost_usd: null,
    findings: [{ code: "total_mismatch", message: "245.00 + 49.00 is not 295.00", fields: ["total"] }],
    route: "review",
    reasons: ["rule:total_mismatch", "low_confidence:total"],
    created_at: "2026-11-27T10:01:00Z",
    ...overrides,
  };
}
