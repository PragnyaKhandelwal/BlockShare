// Small shared UI atoms so every page matches the Django app's look.
export function Badge({ kind = "", children }) {
  return <span className={`badge${kind ? ` badge-${kind}` : ""}`}>{children}</span>;
}

export function ModeBadge({ mode }) {
  if (mode === "blockchain") return <Badge kind="chain">⛓ Blockchain</Badge>;
  if (mode === "conventional") return <Badge kind="conv">▦ Conventional</Badge>;
  return <Badge>{mode || "—"}</Badge>;
}

export function PermBadge({ permission }) {
  if (permission === "owner") return <Badge kind="chain">owner</Badge>;
  if (permission === "write") return <Badge kind="ok">write</Badge>;
  if (permission === "read") return <Badge>read</Badge>;
  return <Badge>{permission || "—"}</Badge>;
}

export function StatusBadge({ status }) {
  const map = {
    active: "ok", healthy: "ok", online: "ok", up: "ok",
    warning: "warn", degraded: "warn",
    failed: "bad", down: "bad", offline: "bad",
  };
  return <Badge kind={map[String(status).toLowerCase()] || "warn"}>{status || "—"}</Badge>;
}

export function Card({ title, actions, children }) {
  return (
    <section className="card">
      <header className="card-head">
        {title && <h2>{title}</h2>}
        {actions && <div className="card-actions">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

export function Stat({ label, value, sub }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

export function Field({ label, hint, children }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

export function Empty({ children }) {
  return <p className="empty">{children}</p>;
}

export function Spinner({ label = "Loading…" }) {
  return <Empty><span className="spin" /> {label}</Empty>;
}

export function ErrorText({ children }) {
  if (!children) return null;
  return <p className="form-error">{children}</p>;
}
