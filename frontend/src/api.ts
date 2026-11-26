// Typed client for the backend API. The access token lives in memory only; the refresh token
// is kept in sessionStorage so a reload in the same tab stays signed in. Both are cleared on
// logout. Files (originals, page images, exports) are fetched with the token and handed to the
// browser as object URLs, never as links that would need a cookie.

export type Role = "admin" | "reviewer" | "viewer";

export interface Me {
  id: string;
  email: string;
  full_name: string;
  role: Role;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface DocumentSummary {
  id: string;
  reference: string;
  original_filename: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
  source: string;
  status: string;
  page_count: number | null;
  has_text_layer: boolean | null;
  doc_type: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface Job {
  id: string;
  kind: string;
  status: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface DocumentDetail extends DocumentSummary {
  pages: { page_no: number; width_pt: number; height_pt: number; text_chars: number; text_source: string }[];
  jobs: Job[];
}

export interface Evidence {
  page: number;
  line: number;
  text: string;
  bbox: [number, number, number, number];
  ocr_conf: number;
  score: number;
}

export interface FieldEvidence {
  evidence: Evidence | null;
  grounded: boolean | null;
  confidence: number | null;
}

export interface Finding {
  code: string;
  message: string;
  fields: string[];
}

export type FieldValue = string | boolean | null;
export type Row = Record<string, FieldValue>;

export interface Extraction {
  id: string;
  version: number;
  status: string;
  doc_type: string;
  classification: { doc_type: string; confidence: number };
  data: Record<string, FieldValue | Row[]>;
  evidence: { fields: Record<string, FieldEvidence>; tables: Record<string, Record<string, { grounded: boolean | null; confidence: number | null; line: [number, number] | null }>[]> };
  provider: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  cost_usd: number | null;
  findings: Finding[];
  route: string | null;
  reasons: string[];
  created_at: string;
}

export interface ReviewItem {
  document: DocumentSummary;
  extraction_version: number;
  reasons: string[];
  findings: Finding[];
}

export interface Delivery {
  target: string;
  status: string;
  attempts: number;
  external_id: string | null;
  remote_id: string | null;
  http_status: number | null;
  last_error: string | null;
  delivered_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Correction {
  field: string;
  old_value: unknown;
  new_value: unknown;
  user_id: string | null;
  created_at: string;
}

export interface UploadResult {
  duplicate: boolean;
  document: DocumentSummary;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: { field: string; msg: string }[] = [],
  ) {
    super(message);
  }
}

const REFRESH_KEY = "extract.refresh";
let accessToken: string | null = null;
let onSignedOut: (() => void) | null = null;

export function setSignedOutHandler(handler: () => void): void {
  onSignedOut = handler;
}

export function hasSession(): boolean {
  return accessToken !== null || sessionStorage.getItem(REFRESH_KEY) !== null;
}

function storeTokens(access: string, refresh: string): void {
  accessToken = access;
  sessionStorage.setItem(REFRESH_KEY, refresh);
}

export function clearTokens(): void {
  accessToken = null;
  sessionStorage.removeItem(REFRESH_KEY);
}

async function parseError(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as {
      error?: { code?: string; message?: string; details?: { field: string; msg: string }[] };
    };
    return new ApiError(
      response.status,
      body.error?.code ?? "error",
      body.error?.message ?? response.statusText,
      Array.isArray(body.error?.details) ? body.error.details : [],
    );
  } catch {
    return new ApiError(response.status, "error", response.statusText || "Request failed");
  }
}

let refreshing: Promise<boolean> | null = null;

async function refresh(): Promise<boolean> {
  const token = sessionStorage.getItem(REFRESH_KEY);
  if (!token) return false;
  refreshing ??= (async () => {
    const response = await fetch("/api/v1/auth/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: token }),
    });
    if (!response.ok) {
      clearTokens();
      return false;
    }
    const body = (await response.json()) as { access_token: string; refresh_token: string };
    storeTokens(body.access_token, body.refresh_token);
    return true;
  })().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

async function send(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  if (accessToken === null && !(await refresh())) {
    onSignedOut?.();
    throw new ApiError(401, "unauthorized", "Please sign in");
  }
  const headers = new Headers(init.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...init, headers });
  if (response.status === 401 && retry && (await refresh())) {
    return send(path, init, false);
  }
  if (response.status === 401) {
    clearTokens();
    onSignedOut?.();
  }
  if (!response.ok) throw await parseError(response);
  return response;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body) });
}

/** A protected file as an object URL (revoke it when done). */
export async function objectUrl(path: string): Promise<string> {
  const response = await send(path);
  return URL.createObjectURL(await response.blob());
}

/** Download a protected file under a given name. */
export async function download(path: string, filename: string): Promise<void> {
  const url = await objectUrl(path);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export interface DocumentFilters {
  status?: string;
  limit?: number;
  offset?: number;
}

export const api = {
  async login(email: string, password: string): Promise<void> {
    const response = await fetch("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (!response.ok) throw await parseError(response);
    const body = (await response.json()) as { access_token: string; refresh_token: string };
    storeTokens(body.access_token, body.refresh_token);
  },
  async logout(): Promise<void> {
    const token = sessionStorage.getItem(REFRESH_KEY);
    try {
      if (token) await post("/api/v1/auth/logout", { refresh_token: token });
    } finally {
      clearTokens();
    }
  },
  me: () => request<Me>("/api/v1/me"),
  documents: (filters: DocumentFilters = {}) => {
    const query = new URLSearchParams({
      limit: String(filters.limit ?? 25),
      offset: String(filters.offset ?? 0),
    });
    if (filters.status) query.set("status", filters.status);
    return request<Page<DocumentSummary>>(`/api/v1/documents?${query}`);
  },
  document: (id: string) => request<DocumentDetail>(`/api/v1/documents/${id}`),
  extraction: (id: string) => request<Extraction>(`/api/v1/documents/${id}/extraction`),
  deliveries: (id: string) => request<Delivery[]>(`/api/v1/documents/${id}/deliveries`),
  corrections: (id: string) => request<Correction[]>(`/api/v1/documents/${id}/corrections`),
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<UploadResult>("/api/v1/documents", { method: "POST", body: form });
  },
  queue: () => request<Page<ReviewItem>>("/api/v1/review/queue?limit=100"),
  approve: (id: string, corrections: Record<string, FieldValue>, lineItems: Row[] | null, note: string) =>
    post<DocumentSummary>(`/api/v1/documents/${id}/review`, {
      decision: "approve",
      corrections,
      line_items: lineItems,
      note: note || null,
    }),
  reject: (id: string, note: string) =>
    post<DocumentSummary>(`/api/v1/documents/${id}/review`, { decision: "reject", note }),
  reprocess: (id: string) => post<{ queued: boolean }>(`/api/v1/documents/${id}/reprocess`, {}),
  masterData: () => request<Record<string, number>>("/api/v1/master-data"),
};
