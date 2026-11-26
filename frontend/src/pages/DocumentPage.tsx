import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router";
import {
  ApiError,
  api,
  download,
  objectUrl,
  type Correction,
  type Delivery,
  type DocumentDetail,
  type Extraction,
  type FieldValue,
  type Row,
} from "../api";
import { useSession } from "../App";
import { Badge, ErrorNote, Facts, Panel, duration, formatDate, humanize, reasonLabel } from "../components/ui";

const REVIEWABLE = new Set(["needs_review", "auto_accepted", "extracted", "exported"]);
const BUSY = new Set(["received", "preprocessing", "preprocessed", "extracting"]);
const LINE_COLUMNS = ["description", "quantity", "unit_price", "tax_rate", "amount"];

function Confidence({ value, grounded }: { value: number | null | undefined; grounded: boolean | null | undefined }) {
  if (grounded === false) return <span className="conf bad" title="Not found on the page">not on page</span>;
  if (value === null || value === undefined) return null;
  const tone = value >= 0.9 ? "good" : value >= 0.6 ? "warn" : "bad";
  return (
    <span className={`conf ${tone}`} title="Found on the page; OCR confidence of that line">
      {Math.round(value * 100)}%
    </span>
  );
}

function PageViewer({
  documentId,
  pageCount,
  page,
  setPage,
  box,
}: {
  documentId: string;
  pageCount: number;
  page: number;
  setPage: (n: number) => void;
  box: [number, number, number, number] | null;
}) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let url: string | null = null;
    setFailed(false);
    objectUrl(`/api/v1/documents/${documentId}/pages/${page}/image`)
      .then((u) => {
        url = u;
        setSrc(u);
      })
      .catch(() => setFailed(true));
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [documentId, page]);
  return (
    <div className="viewer">
      <div className="viewer-bar">
        <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page">
          ‹
        </button>
        <span>
          Page {page} of {pageCount}
        </span>
        <button type="button" disabled={page >= pageCount} onClick={() => setPage(page + 1)} aria-label="Next page">
          ›
        </button>
      </div>
      <div className="viewer-page">
        {failed && <p className="empty">No page image yet.</p>}
        {src && <img src={src} alt={`Page ${page}`} />}
        {src && box && (
          <div
            className="highlight"
            style={{
              left: `${box[0] * 100}%`,
              top: `${box[1] * 100}%`,
              width: `${(box[2] - box[0]) * 100}%`,
              height: `${(box[3] - box[1]) * 100}%`,
            }}
          />
        )}
      </div>
    </div>
  );
}

export function DocumentPage() {
  const { documentId = "" } = useParams();
  const { can } = useSession();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [run, setRun] = useState<Extraction | null>(null);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [corrections, setCorrections] = useState<Correction[]>([]);
  const [values, setValues] = useState<Record<string, FieldValue>>({});
  const [lines, setLines] = useState<Row[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const detail = await api.document(documentId);
      setDoc(detail);
      const extraction = await api.extraction(documentId).catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      });
      setRun(extraction);
      if (extraction) {
        const scalars: Record<string, FieldValue> = {};
        for (const [key, value] of Object.entries(extraction.data)) {
          if (!Array.isArray(value)) scalars[key] = value;
        }
        setValues(scalars);
        setLines(((extraction.data.line_items as Row[] | undefined) ?? []).map((r) => ({ ...r })));
      }
      setDeliveries(await api.deliveries(documentId));
      setCorrections(await api.corrections(documentId));
    } catch {
      setError("Could not load the document");
    }
  }, [documentId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!doc || !BUSY.has(doc.status)) return;
    const timer = setInterval(() => void load(), 4000);
    return () => clearInterval(timer);
  }, [doc, load]);

  const original = useMemo(() => {
    const scalars: Record<string, FieldValue> = {};
    for (const [key, value] of Object.entries(run?.data ?? {})) if (!Array.isArray(value)) scalars[key] = value;
    return scalars;
  }, [run]);
  const changed = Object.keys(values).filter((k) => values[k] !== original[k]);
  const linesChanged = JSON.stringify(lines) !== JSON.stringify(run?.data.line_items ?? []);
  const editable = can("reviewer") && !!doc && REVIEWABLE.has(doc.status) && run?.status === "extracted";
  const evidence = selected ? run?.evidence.fields[selected]?.evidence ?? null : null;

  function select(field: string) {
    setSelected(field);
    const ev = run?.evidence.fields[field]?.evidence;
    if (ev) setPage(ev.page);
  }

  async function approve() {
    setBusy(true);
    setError(null);
    try {
      const corrections: Record<string, FieldValue> = {};
      for (const key of changed) corrections[key] = values[key] === "" ? null : (values[key] ?? null);
      await api.approve(documentId, corrections, linesChanged ? lines : null, note);
      setMessage(changed.length || linesChanged ? "Approved with your corrections." : "Approved.");
      setNote("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Approval failed");
    } finally {
      setBusy(false);
    }
  }

  async function reject() {
    if (!note.trim()) {
      setError("Say why the document is rejected.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.reject(documentId, note);
      setMessage("Rejected.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Rejection failed");
    } finally {
      setBusy(false);
    }
  }

  if (!doc) {
    return (
      <div className="page">
        <ErrorNote error={error} />
        {!error && <p role="status">Loading…</p>}
      </div>
    );
  }

  const flagged = new Set((run?.findings ?? []).flatMap((f) => f.fields.map((x) => x.split(".")[0])));
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="crumbs">
            <Link to="/">Documents</Link> / {doc.reference}
          </p>
          <h1>
            {doc.reference} <Badge value={doc.status} />
          </h1>
          <p className="muted">
            {humanize(doc.doc_type)} · {doc.original_filename} · {doc.page_count ?? "?"} page(s)
          </p>
        </div>
        <div className="actions">
          <button type="button" onClick={() => void download(`/api/v1/documents/${doc.id}/file`, doc.original_filename)}>
            Original
          </button>
          {run && (
            <button
              type="button"
              onClick={() => void download(`/api/v1/documents/${doc.id}/export.json`, `${doc.reference}.json`)}
            >
              Export JSON
            </button>
          )}
        </div>
      </header>
      <ErrorNote error={error} />
      {message && (
        <div className="alert success" role="status">
          {message}
        </div>
      )}
      {doc.error_message && (
        <div className="alert error" role="alert">
          {humanize(doc.error_code)}: {doc.error_message}
        </div>
      )}
      {!run && BUSY.has(doc.status) && <p role="status">Reading and extracting… this page updates by itself.</p>}

      {run && (
        <div className="review">
          <PageViewer
            documentId={doc.id}
            pageCount={doc.page_count ?? 1}
            page={page}
            setPage={setPage}
            box={evidence && evidence.page === page ? evidence.bbox : null}
          />
          <div className="review-side">
            {(run.reasons.length > 0 || run.findings.length > 0) && (
              <Panel title="Why a person should look">
                <ul className="chips">
                  {run.reasons.map((r) => (
                    <li key={r} className={r.startsWith("rule:") ? "chip warn" : "chip"}>
                      {reasonLabel(r)}
                    </li>
                  ))}
                </ul>
                {run.findings.length > 0 && (
                  <ul className="findings">
                    {run.findings.map((f) => (
                      <li key={f.code + f.message}>
                        <strong>{humanize(f.code)}</strong>: {f.message}
                      </li>
                    ))}
                  </ul>
                )}
              </Panel>
            )}

            <Panel title="Fields" actions={<span className="muted small">Click a field to see it on the page</span>}>
              <div className="fields">
                {Object.entries(values).map(([key, value]) => {
                  const ev = run.evidence.fields[key];
                  return (
                    <div
                      key={key}
                      className={`field${selected === key ? " selected" : ""}${flagged.has(key) ? " flagged" : ""}`}
                    >
                      <label htmlFor={`f-${key}`} onClick={() => select(key)}>
                        {humanize(key)}
                        <Confidence value={ev?.confidence} grounded={ev?.grounded} />
                      </label>
                      {typeof value === "boolean" ? (
                        <input
                          id={`f-${key}`}
                          type="checkbox"
                          checked={value}
                          disabled={!editable}
                          onChange={(e) => setValues({ ...values, [key]: e.target.checked })}
                        />
                      ) : (
                        <input
                          id={`f-${key}`}
                          value={value ?? ""}
                          readOnly={!editable}
                          onFocus={() => select(key)}
                          onChange={(e) => setValues({ ...values, [key]: e.target.value })}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </Panel>

            {(lines.length > 0 || editable) && (
              <Panel title={`Line items (${lines.length})`}>
                <div className="table-wrap">
                  <table className="table compact">
                    <thead>
                      <tr>
                        {LINE_COLUMNS.filter((c) => lines.some((l) => c in l)).map((c) => (
                          <th key={c}>{humanize(c)}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {lines.map((line, i) => (
                        <tr key={i}>
                          {LINE_COLUMNS.filter((c) => lines.some((l) => c in l)).map((c) => (
                            <td key={c}>
                              <input
                                aria-label={`Line ${i + 1} ${humanize(c)}`}
                                value={(line[c] as string | null) ?? ""}
                                readOnly={!editable}
                                onChange={(e) => {
                                  const next = lines.map((l) => ({ ...l }));
                                  const row = next[i];
                                  if (row) row[c] = e.target.value;
                                  setLines(next);
                                }}
                              />
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            )}

            {editable && (
              <Panel title="Decision">
                <label className="stack">
                  Note
                  <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={500} />
                </label>
                <p className="muted small">
                  {changed.length + (linesChanged ? 1 : 0) > 0
                    ? `${changed.length} field(s)${linesChanged ? " and the line items" : ""} changed; the checks run again on approval.`
                    : "No changes."}
                </p>
                <div className="actions">
                  <button type="button" className="primary" disabled={busy} onClick={() => void approve()}>
                    Approve
                  </button>
                  <button type="button" className="danger" disabled={busy} onClick={() => void reject()}>
                    Reject
                  </button>
                </div>
              </Panel>
            )}

            <Panel title="Extraction">
              <Facts
                rows={[
                  ["Version", `${run.version}${run.provider === "review" ? " (reviewed)" : ""}`],
                  ["Model", `${run.provider} / ${run.model}`],
                  ["Model time", duration(run.latency_ms)],
                  ["Tokens", `${run.input_tokens} in, ${run.output_tokens} out`],
                  ["Classified as", `${humanize(run.classification.doc_type)} (${Math.round(run.classification.confidence * 100)}%)`],
                  ["Created", formatDate(run.created_at)],
                ]}
              />
            </Panel>

            {deliveries.length > 0 && (
              <Panel title="Deliveries">
                <table className="table compact">
                  <thead>
                    <tr>
                      <th>Target</th>
                      <th>Status</th>
                      <th>Record</th>
                      <th>When</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deliveries.map((d) => (
                      <tr key={d.target + d.created_at}>
                        <td>{d.target === "erp" ? "ERP" : "Webhook"}</td>
                        <td>
                          <Badge value={d.status} />
                          {d.last_error && <div className="muted small">{d.last_error}</div>}
                        </td>
                        <td className="small">{d.remote_id ? `#${d.remote_id}` : d.external_id ?? "—"}</td>
                        <td>{formatDate(d.delivered_at ?? d.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Panel>
            )}

            {corrections.length > 0 && (
              <Panel title="Corrections">
                <ul className="findings">
                  {corrections.map((c, i) => (
                    <li key={i}>
                      <strong>{humanize(c.field)}</strong>: {String(c.old_value ?? "—")} → {String(c.new_value ?? "—")}
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
          </div>
        </div>
      )}

      <Panel title="Processing">
        <table className="table compact">
          <thead>
            <tr>
              <th>Step</th>
              <th>Status</th>
              <th className="num">Attempts</th>
              <th className="num">Took</th>
            </tr>
          </thead>
          <tbody>
            {doc.jobs.map((j) => (
              <tr key={j.id}>
                <td>{humanize(j.kind)}</td>
                <td>
                  <Badge value={j.status} />
                  {j.last_error && <div className="muted small">{j.last_error}</div>}
                </td>
                <td className="num">{j.attempts}</td>
                <td className="num">{duration(j.duration_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </div>
  );
}
