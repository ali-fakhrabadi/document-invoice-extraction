import type { ReactNode } from "react";

const TONES: Record<string, string> = {
  auto_accepted: "good",
  approved: "good",
  exported: "good",
  delivered: "good",
  done: "good",
  extracted: "info",
  needs_review: "warn",
  pending: "info",
  queued: "info",
  running: "info",
  received: "neutral",
  preprocessing: "info",
  preprocessed: "info",
  extracting: "info",
  skipped: "neutral",
  rejected: "neutral",
  failed: "bad",
  dead: "bad",
};

export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  return value.replace(/[_.]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function Badge({ value, label }: { value: string | null | undefined; label?: string }) {
  const tone = TONES[value ?? ""] ?? "neutral";
  return <span className={`badge ${tone}`}>{label ?? humanize(value)}</span>;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;
}

export function size(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
}

export function Panel({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  const id = `panel-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <section className="panel" aria-labelledby={id}>
      <header className="panel-head">
        <h2 id={id}>{title}</h2>
        {actions}
      </header>
      {children}
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function ErrorNote({ error }: { error: string | null }) {
  return error ? (
    <div className="alert error" role="alert">
      {error}
    </div>
  ) : null;
}

export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="facts">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** "rule:total_mismatch" -> "Total mismatch", "low_confidence:total" -> "Low confidence: total" */
export function reasonLabel(reason: string): string {
  const [kind, detail] = reason.split(":", 2);
  if (kind === "rule") return humanize(detail);
  if (kind === "missing") return `Missing: ${humanize(detail)}`;
  if (kind === "low_confidence") return `Not clearly on the page: ${humanize(detail)}`;
  return humanize(reason);
}
