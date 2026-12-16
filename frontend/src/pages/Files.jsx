import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, formatBytes, formatWhen, shortHash } from "../api";
import { Card, ModeBadge, PermBadge } from "../ui.jsx";

// My files and shared-with-me: the two coordinator-driven listings.
export default function Files({ shared }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");

  const load = () => {
    const path = shared ? "/shared-with-me/" : "/files/";
    api.get(path).then(setRows).catch((e) => setError(e.message));
  };
  useEffect(load, [shared]);

  return (
    <>
      <div className="page-head">
        <h1>{shared ? "Shared with me" : "My files"}</h1>
        <div className="spacer" />
        {!shared && <Link className="btn" to="/upload">Upload</Link>}
      </div>
      {error && <p className="form-error">{error}</p>}
      <Card title={shared ? "Granted access" : "Owned files"}>
        {rows === null && <p className="empty"><span className="spin" /> Loading…</p>}
        {rows !== null && !rows.length && (
          <p className="empty">
            {shared ? "Nothing has been shared with you yet." : (
              <>No files yet — <Link to="/upload">upload your first file</Link>.</>
            )}
          </p>
        )}
        {rows !== null && !!rows.length && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Size</th>
                  <th>{shared ? "Owner" : "Permission"}</th>
                  {shared && <th>Mode</th>}
                  <th>Versions</th>
                  <th>Chain id</th>
                  <th>Updated</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((f) => (
                  <tr key={f.id}>
                    <td><Link to={`/files/${f.id}`}>{f.name}</Link></td>
                    <td>{formatBytes(f.size)}</td>
                    <td>{shared ? f.owner : <PermBadge permission={f.permission} />}</td>
                    {shared && <td><ModeBadge mode={f.coordinator} /></td>}
                    <td className="mono">v{f.latest_version}</td>
                    <td><span className="mono muted">{f.on_chain ? shortHash(f.chain_id) : "—"}</span></td>
                    <td className="muted">{formatWhen(f.updated_at)}</td>
                    <td>
                      <Link className="btn ghost" to={`/files/${f.id}`}>Open →</Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
