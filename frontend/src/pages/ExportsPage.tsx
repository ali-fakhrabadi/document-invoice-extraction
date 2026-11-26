import { useEffect, useState } from "react";
import { api, download } from "../api";
import { ErrorNote, Facts, Panel, humanize } from "../components/ui";

const TYPES = ["", "invoice", "credit_note", "receipt", "purchase_order", "claim_form"];

export function ExportsPage() {
  const [docType, setDocType] = useState("");
  const [master, setMaster] = useState<Record<string, number> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .masterData()
      .then(setMaster)
      .catch(() => setError("Could not load the master data summary"));
  }, []);

  const query = docType ? `?doc_type=${docType}` : "";
  async function get(path: string, name: string) {
    setError(null);
    try {
      await download(`${path}${query}`, name);
    } catch {
      setError("The export failed");
    }
  }

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Exports</h1>
          <p className="muted">Accepted documents only: approved by a reviewer or accepted automatically.</p>
        </div>
      </header>
      <ErrorNote error={error} />
      <Panel title="Download">
        <div className="actions">
          <label className="filter">
            Type
            <select value={docType} onChange={(e) => setDocType(e.target.value)}>
              {TYPES.map((t) => (
                <option key={t} value={t}>
                  {t ? humanize(t) : "All types"}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="primary" onClick={() => void get("/api/v1/exports/documents.csv", "documents.csv")}>
            Documents (CSV)
          </button>
          <button type="button" onClick={() => void get("/api/v1/exports/line-items.csv", "line-items.csv")}>
            Line items (CSV)
          </button>
        </div>
        <p className="muted small">
          One document as JSON (the same body the webhook sends) is on each document&apos;s page.
        </p>
      </Panel>
      <Panel title="Deliveries">
        <p>
          Every accepted document is sent automatically: to the ERP as a vendor bill or vendor credit (upserted by
          external ID, so a correction updates the same record) and to a webhook signed with HMAC-SHA256. Each
          document&apos;s page shows what was delivered and when.
        </p>
      </Panel>
      <Panel title="Master data used by the checks">
        {master && (
          <Facts
            rows={[
              ["Vendors", master.vendors],
              ["Purchase orders", master.purchase_orders],
              ["Goods receipts", master.goods_receipts],
              ["Own companies", master.companies],
            ]}
          />
        )}
      </Panel>
    </div>
  );
}
