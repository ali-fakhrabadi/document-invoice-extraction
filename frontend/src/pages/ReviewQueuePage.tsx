import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type Page, type ReviewItem } from "../api";
import { Empty, ErrorNote, formatDate, humanize, reasonLabel } from "../components/ui";

export function ReviewQueuePage() {
  const [page, setPage] = useState<Page<ReviewItem> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .queue()
      .then(setPage)
      .catch(() => setError("Could not load the review queue"));
  }, []);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Review queue</h1>
          <p className="muted">
            {page ? `${page.total} documents wait for a person, oldest first` : "Loading…"}
          </p>
        </div>
      </header>
      <ErrorNote error={error} />
      {page && page.items.length === 0 && <Empty>Nothing to review.</Empty>}
      {page && page.items.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Reference</th>
                <th className="wide-only">Type</th>
                <th>Why it is here</th>
                <th className="wide-only">Received</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((item) => (
                <tr key={item.document.id}>
                  <td>
                    <Link to={`/documents/${item.document.id}`}>{item.document.reference}</Link>
                    <div className="muted small truncate">{item.document.original_filename}</div>
                  </td>
                  <td className="wide-only">{humanize(item.document.doc_type)}</td>
                  <td>
                    <ul className="chips">
                      {item.reasons.map((r) => (
                        <li key={r} className={r.startsWith("rule:") ? "chip warn" : "chip"}>
                          {reasonLabel(r)}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td className="wide-only">{formatDate(item.document.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
