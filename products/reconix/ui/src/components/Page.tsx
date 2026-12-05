import React from "react";
import { Link } from "react-router-dom";

export function Page({ title, crumbs, actions, children }: { title: React.ReactNode; crumbs?: { to?: string; label: string }[]; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <>
      <div className="topbar">
        <div>
          {crumbs && <div className="crumbs">{crumbs.map((c, i) => <span key={i}>{c.to ? <Link to={c.to}>{c.label}</Link> : c.label}{i < crumbs.length - 1 ? " / " : ""}</span>)}</div>}
          <h1>{title}</h1>
        </div>
        <div className="row">{actions}</div>
      </div>
      <div className="page">{children}</div>
    </>
  );
}
