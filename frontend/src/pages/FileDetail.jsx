import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, formatBytes, formatWhen, shortHash } from "../api";
import {
  Badge, Card, ErrorText, Field, ModeBadge, PermBadge, Spinner, StatusBadge,
} from "../ui.jsx";

// One file end to end: metadata, download, deep Merkle verification, the
// version history with restore, and (for owners) sharing / rename / transfer.
export default function FileDetail() {
  const { id } = useParams();
  const navigate = useNavigate();

  const [file, setFile] = useState(null);
  const [chunks, setChunks] = useState(null);
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(""); // which action is in flight

  const load = () =>
    api.get(`/files/${id}/`).then(setFile).catch((e) => setError(e.message));
  useEffect(() => {
    setFile(null); setReport(null); setError("");
    load();
    api.get(`/files/${id}/chunks/`).then(setChunks).catch(() => setChunks([]));
  }, [id]);

  const act = async (name, fn, done) => {
    setError(""); setOk(""); setBusy(name);
    try {
      const result = await fn();
      setOk(done);
      if (done === undefined && result) setOk(String(result));
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  // The token travels in a header, so the file is fetched as a blob and
  // handed to the browser via an object URL instead of a plain <a href>.
  const download = async (version) => {
    setError("");
    try {
      const res = await api.get(`/files/${id}/download/${version ? `?version=${version}` : ""}`, { raw: true });
      if (!res.ok) throw new Error((await res.json()).detail || `Download failed (${res.status}).`);
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = file?.name || "download";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e.message);
    }
  };

  const verify = () => act("verify", async () => {
    const r = await api.post(`/files/${id}/verify/`, file.latest_version ? { version: file.latest_version } : {});
    setReport(r);
    setOk(`Merkle check: ${r.status} — served root matches ${r.status === "VALID" ? "" : "NOT "}the registered root.`);
  }, undefined);

  const restore = (version) => act("restore", () => api.post(`/files/${id}/restore/`, { version }), `Version ${version} restored as the latest.`);

  const remove = async () => {
    if (!window.confirm(`Delete '${file.name}' and every version? This cannot be undone.`)) return;
    await act("delete", () => api.delete(`/files/${id}/`));
    navigate("/files");
  };

  if (!file) return <><h1 className="page-head">File</h1>{error ? <ErrorText>{error}</ErrorText> : <Spinner />}</>;

  const isOwner = file.permission === "owner";
  const canWrite = isOwner || file.permission === "write";
  const latest = file.versions.find((v) => v.number === file.latest_version) || file.versions[0];

  return (
    <>
      <div className="page-head">
        <h1 style={{ overflowWrap: "anywhere" }}>{file.name}</h1>
        <div className="spacer" />
        <PermBadge permission={file.permission} />
        <ModeBadge mode={file.coordinator} />
      </div>
      <ErrorText>{error}</ErrorText>
      {ok && <p className="form-ok">{ok}</p>}

      <div className="stats">
        <Card title="Metadata"><dl className="kv">
          <dt>Owner</dt><dd>{file.owner}</dd>
          <dt>Size</dt><dd className="mono">{formatBytes(file.size)}</dd>
          <dt>MIME type</dt><dd className="mono">{file.mime_type || "—"}</dd>
          <dt>Latest version</dt><dd className="mono">v{file.latest_version}</dd>
          <dt>Merkle root</dt><dd className="mono">{latest ? shortHash(latest.merkle_root) : "—"}</dd>
          <dt>Chain id</dt><dd className="mono">{file.on_chain ? shortHash(file.chain_id) : "not registered"}</dd>
          <dt>Updated</dt><dd className="muted">{formatWhen(file.updated_at)}</dd>
        </dl></Card>
        <Card title="Actions">
          <div className="pill-row" style={{ margin: 0 }}>
            <button className="btn" onClick={() => download()} disabled={!!busy}>Download</button>
            <button className="btn secondary" onClick={verify} disabled={!!busy}>
              {busy === "verify" ? "Verifying…" : "Verify integrity"}
            </button>
            <Link className="btn ghost" to="/files">Back</Link>
            {isOwner && <button className="btn danger" onClick={remove} disabled={!!busy}>Delete</button>}
          </div>
        </Card>
      </div>

      {report && (
        <Card title={`Integrity report — ${report.status}`}
          actions={<StatusBadge status={report.status === "VALID" ? "ok" : "bad"} />}>
          <dl className="kv">
            <dt>Registered root</dt><dd className="mono">{report.registered_root}</dd>
            <dt>Served root</dt><dd className="mono">{report.served_root}</dd>
            <dt>Recoverable</dt><dd>{report.recoverable ? "every chunk has a healthy replica" : "some chunks are lost"}</dd>
            {report.on_chain && <><dt>On-chain proofs</dt><dd>{report.on_chain.chunks.filter(Boolean).length}/{report.on_chain.chunks.length} valid</dd></>}
          </dl>
        </Card>
      )}

      <VersionsCard file={file} chunks={chunks} canWrite={canWrite} busy={busy}
        onDownload={download} onRestore={restore} act={act} />

      <SharingCard file={file} isOwner={isOwner} act={act} />
    </>
  );
}
