import type { ReactNode } from "react";
import { NavLink } from "react-router";
import { useSession } from "../App";

export function Logo() {
  return (
    <svg className="logo" viewBox="0 0 64 64" aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="#0D1117" />
      <path d="M20 12h18l10 10v30H20z" fill="none" stroke="#3FB950" strokeWidth="4" strokeLinejoin="round" />
      <path d="M26 30h16M26 38h16M26 46h9" stroke="#38BDF8" strokeWidth="4" strokeLinecap="round" />
    </svg>
  );
}

const ROLE_LABEL = { admin: "Admin", reviewer: "Reviewer", viewer: "Viewer" } as const;

export function Shell({ children }: { children: ReactNode }) {
  const { me, signOut } = useSession();
  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <Logo />
          <div>
            <strong>Document Extraction</strong>
            <span>Ledgerline Accounts Payable</span>
          </div>
        </div>
        <nav>
          <NavLink to="/" end>
            Documents
          </NavLink>
          <NavLink to="/review">Review queue</NavLink>
          <NavLink to="/exports">Exports</NavLink>
        </nav>
        <div className="sidebar-footer">
          <div className="who">
            <span className="avatar" aria-hidden="true">
              {(me?.full_name || me?.email || "?").slice(0, 1).toUpperCase()}
            </span>
            <div>
              <div className="who-name">{me?.full_name || me?.email}</div>
              <div className="who-role">{me ? ROLE_LABEL[me.role] : ""}</div>
            </div>
          </div>
          <button type="button" className="link-button" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="content">{children}</main>
    </div>
  );
}
