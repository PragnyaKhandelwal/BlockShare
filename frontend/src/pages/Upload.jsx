import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { API_URL, formatBytes, getToken } from "../api";
import { Badge } from "../ui.jsx";

// Upload files one after another through POST /api/files/upload/ (multipart),
// with per-file progress, cancellation and retry - mirrors the Django upload page.
export default function Upload() {
  const [rows, setRows] = useState([]); // {file, status, progress, error, fileId}
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const batchRef = useRef(0);
  const inputRef = useRef(null);

  const patch = (i, data) => setRows((rs) => rs.map((r, idx) => (idx === i ? { ...r, ...data } : r)));

  const pick = (list) => {
    const existing = new Set(rows.map((r) => r.file.name + r.file.size));
    const fresh = [...list].filter((f) => !existing.has(f.name + f.size));
    if (fresh.length) {
      setRows((rs) => [...rs, ...fresh.map((file) => ({ file, status: "waiting", progress: 0, error: "" }))]);
    }
  };

  // One request per file; resolves when the XHR settles either way so the
  // queue can move on. The batch token lets cancelAll() invalidate retries.
  const send = (row, i, batch) =>
    new Promise((resolve) => {
      const xhr = new XMLHttpRequest();
      const form = new FormData();
      form.append("file", row.file);

      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && batch === batchRef.current) patch(i, { progress: e.loaded / e.total });
      };
      xhr.onload = () => {
        if (batch !== batchRef.current) return resolve();
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch { /* non-JSON error body */ }
        if (xhr.status >= 200 && xhr.status < 300) {
          patch(i, { status: "done", progress: 1, fileId: data.id });
        } else {
          const first = Object.values(data)[0];
          patch(i, { status: "failed", error: data.detail || (Array.isArray(first) ? first.join(" ") : first) || `Upload failed (${xhr.status}).` });
        }
        resolve();
      };
      xhr.onerror = () => { patch(i, { status: "failed", error: "Network error." }); resolve(); };
      xhr.onabort = () => resolve();
      xhr.open("POST", `${API_URL}/api/files/upload/`);
      xhr.setRequestHeader("Authorization", `Token ${getToken()}`);
      xhr.send(form);
    });

  const start = async (onlyFailed = false) => {
    const snapshot = onlyFailed
      ? rows.map((r) => (r.status === "failed" ? { ...r, status: "waiting" } : r))
      : rows;
    if (onlyFailed) setRows(snapshot);
    const pending = snapshot.map((r, i) => [r, i]).filter(([r]) => r.status === "waiting");
    if (!pending.length) return;
    batchRef.current += 1;
    const batch = batchRef.current;
    setBusy(true);
    for (const [row, i] of pending) {
      if (batch !== batchRef.current) break; // cancelled mid-flight
      patch(i, { status: "uploading", progress: 0 });
      await send(row, i, batch);
    }
    setBusy(false);
  };

  const cancelAll = () => {
    batchRef.current += 1; // invalidates in-flight XHR callbacks
    setRows((rs) => rs.map((r) => (r.status === "uploading" || r.status === "waiting" ? { ...r, status: "cancelled" } : r)));
    setBusy(false);
  };

  const done = rows.filter((r) => r.status === "done").length;
  const failed = rows.filter((r) => r.status === "failed").length;

  return (
    <>
      <div className="page-head">
        <h1>Upload files</h1>
        <div className="spacer" />
        <Link className="btn ghost" to="/files">Back to files</Link>
      </div>

      <div
        className={`dropzone${drag ? " drag" : ""}`}
        onClick={() => inputRef.current && inputRef.current.click()}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files); }}
      >
        Drag & drop files here, or click to browse
      </div>
      <input
        ref={inputRef} type="file" multiple hidden
        onChange={(e) => { pick(e.target.files); e.target.value = ""; }}
      />

      {rows.length > 0 && (
        <div className="pill-row">
          <button className="btn" disabled={busy || !rows.some((r) => r.status === "waiting")} onClick={() => start()}>
            Start upload
          </button>
          {failed > 0 && (
            <button className="btn secondary" disabled={busy} onClick={() => start(true)}>Retry failed ({failed})</button>
          )}
          <button className="btn ghost" disabled={!busy} onClick={cancelAll}>Cancel upload</button>
          {busy && <Badge kind="chain">{done}/{rows.length} sent</Badge>}
        </div>
      )}

      <div className="upload-list">
        {rows.map((row, i) => (
          <div className="upload-row" key={`${row.file.name}-${row.file.size}-${i}`}>
            <span className="name">{row.file.name}</span>
            <span className="muted">{formatBytes(row.file.size)}</span>
            {row.status === "uploading" && (
              <>
                <div className="progress"><div className="progress-bar" style={{ width: `${Math.round(row.progress * 100)}%` }} /></div>
                <Badge kind="chain">{Math.round(row.progress * 100)}%</Badge>
              </>
            )}
            {row.status === "waiting" && <Badge>Waiting…</Badge>}
            {row.status === "done" && row.fileId && <Link className="btn ghost" to={`/files/${row.fileId}`}>Done — open →</Link>}
            {row.status === "failed" && <Badge kind="bad">{row.error}</Badge>}
            {row.status === "cancelled" && <Badge kind="warn">Cancelled</Badge>}
          </div>
        ))}
      </div>
    </>
  );
}

