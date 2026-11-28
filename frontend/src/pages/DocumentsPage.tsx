import { useCallback, useEffect, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { ApiError, api, type DocumentSummary, type Page } from "../api";
import { useSession } from "../App";
import { Badge, Empty, ErrorNote, formatDate, humanize, size } from "../components/ui";

const STATUSES = [
  "received",
  "preprocessing",
  "preprocessed",
  "extracting",
  "needs_review",
  "auto_accepted",
  "approved",
  "exported",
  "rejected",
  "failed",
];
const BUSY = new Set(["received", "preprocessing", "preprocessed", "extracting"]);
const LIMIT = 25;

interface UploadNote {
  name: string;
  text: string;
  ok: boolean;
}

export function DocumentsPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const [page, setPage] = useState<Page<DocumentSummary> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<UploadNote[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const status = params.get("status") ?? "";
  const offset = Number(params.get("offset") ?? 0);

  const load = useCallback(() => {
    api
      .documents({ status, limit: LIMIT, offset })
      .then((next) => {
        setPage(next);
        setError(null);
      })
      .catch(() => setError("Could not load documents"));
  }, [status, offset]);

  useEffect(load, [load]);

  // Refresh while documents are being processed.
  const working = page?.items.some((d) => BUSY.has(d.status)) ?? false;
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [working, load]);

  async function upload(files: FileList | File[]) {
    setUploading(true);
    const results: UploadNote[] = [];
    for (const file of Array.from(files)) {
      try {
        const result = await api.upload(file);
        results.push({
          name: file.name,
          ok: true,
          text: result.duplicate
            ? `already uploaded as ${result.document.reference}`
            : `received as ${result.document.reference}`,
        });
      } catch (err) {
        results.push({ name: file.name, ok: false, text: err instanceof ApiError ? err.message : "Upload failed" });
      }
    }
    setNotes(results);
    setUploading(false);
    load();
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files.length) void upload(event.dataTransfer.files);
  }

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    if (event.target.files?.length) void upload(event.target.files);
    event.target.value = "";
  }

  function setStatus(value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set("status", value);
    else next.delete("status");
    next.delete("offset");
    setParams(next);
  }

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Documents</h1>
          <p className="muted">{page ? `${page.total} documents` : "Loading…"}</p>
        </div>
        <label className="filter">
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </select>
        </label>
      </header>

      {can("reviewer") && (
        <div
          className={`dropzone${dragging ? " dragging" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <p>
            <strong>Drop invoices, receipts or claim forms here</strong>
            <br />
            <span className="muted">PDF, PNG, JPEG or TIFF, up to 20 MB each</span>
          </p>
          <button type="button" className="primary" disabled={uploading} onClick={() => input.current?.click()}>
            {uploading ? "Uploading…" : "Choose files"}
          </button>
          <input
            ref={input}
            type="file"
            multiple
            accept="application/pdf,image/png,image/jpeg,image/tiff"
            hidden
            aria-label="Upload documents"
            onChange={onPick}
          />
          {notes.length > 0 && (
            <ul className="upload-notes" aria-live="polite">
              {notes.map((n) => (
                <li key={n.name} className={n.ok ? "ok" : "bad"}>
                  {n.name}: {n.text}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <ErrorNote error={error} />
      {page && page.items.length === 0 && <Empty>No documents yet.</Empty>}
      {page && page.items.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Reference</th>
                <th className="wide-only">File</th>
                <th>Type</th>
                <th>Status</th>
                <th className="num wide-only">Pages</th>
                <th className="wide-only">Received</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link to={`/documents/${d.id}`}>{d.reference}</Link>
                  </td>
                  <td className="truncate wide-only" title={d.original_filename}>
                    {d.original_filename}
                    <span className="muted small"> · {size(d.size_bytes)}</span>
                  </td>
                  <td>{humanize(d.doc_type)}</td>
                  <td>
                    <Badge value={d.status} />
                  </td>
                  <td className="num wide-only">{d.page_count ?? "—"}</td>
                  <td className="wide-only">{formatDate(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {page && page.total > LIMIT && (
        <nav className="pager" aria-label="Pages">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setParams({ ...(status ? { status } : {}), offset: String(Math.max(0, offset - LIMIT)) })}
          >
            Previous
          </button>
          <span className="muted">
            {offset + 1}–{Math.min(offset + LIMIT, page.total)} of {page.total}
          </span>
          <button
            type="button"
            disabled={offset + LIMIT >= page.total}
            onClick={() => setParams({ ...(status ? { status } : {}), offset: String(offset + LIMIT) })}
          >
            Next
          </button>
        </nav>
      )}
    </div>
  );
}
