import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, formatBytes, formatWhen, shortHash } from "../api";
import { useSystem } from "../system.jsx";
import { Card, ErrorText, ModeBadge, Spinner, Stat } from "../ui.jsx";

// Landing page: cluster-wide stats, the live coordination mode and the
// caller's latest transfers.
export default function Dashboard() {
  const { system } = useSystem();
  const [stats, setStats] = useState(null);
  const [transfers, setTransfers] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.get("/stats/").then(setStats).catch((e) => setError(e.message));
    api.get("/transfers/").then(setTransfers).catch(() => setTransfers([]));
  }, []);

  return (
    <>
      <div className="page-head">
        <h1>Dashboard</h1>
        <div className="spacer" />
        {system && <ModeBadge mode={system.mode} />}
      </div>
      <ErrorText>{error}</ErrorText>

      {!stats ? (
        <Spinner />
      ) : (
        <div className="stats">
          <Stat label="Files stored" value={stats.files} sub="live on the cluster" />
          <Stat label="Storage bytes" value={formatBytes(stats.stored_bytes)} sub="after dedup + replication" />
          <Stat
            label="Nodes up"
            value={`${stats.nodes_up}/${stats.nodes_total}`}
            sub={stats.nodes_up < stats.nodes_total ? "some nodes are down" : "cluster healthy"}
          />
          <Stat label="Transfers" value={stats.transfers} sub="uploads + downloads" />
          <Stat label="Chain transactions" value={stats.chain_transactions} sub="signed by user wallets" />
        </div>
      )}

      <Card title="Recent transfers">
        {!transfers ? (
          <Spinner />
        ) : !transfers.length ? (
          <p className="empty">No transfers yet — <Link to="/upload">upload your first file</Link>.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>File</th><th>Direction</th><th>Mode</th><th>Status</th><th>Bytes</th><th>Throughput</th><th>When</th></tr>
              </thead>
              <tbody>
                {transfers.slice(0, 8).map((t) => (
                  <tr key={t.id}>
                    <td>{t.file || "—"}</td>
                    <td><span className="mono">{t.direction}</span></td>
                    <td><ModeBadge mode={t.mode} /></td>
                    <td>
                      <span className={`badge badge-${t.status === "ok" ? "ok" : t.status === "failed" ? "bad" : "warn"}`}>{t.status}</span>
                    </td>
                    <td>{formatBytes(t.bytes)}</td>
                    <td className="mono muted">{t.throughput_mbps ? `${t.throughput_mbps.toFixed(1)} MB/s` : "—"}</td>
                    <td className="muted">{formatWhen(t.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {system && (
        <Card title="Coordination mode">
          <dl className="kv">
            <dt>Mode</dt><dd><ModeBadge mode={system.mode} /></dd>
            <dt>Replication factor</dt><dd className="mono">{system.replication_factor}</dd>
            <dt>Chunk size</dt><dd className="mono">{formatBytes(system.chunk_size)}</dd>
            <dt>Auto repair</dt><dd>{system.auto_repair ? "on" : "off"}</dd>
            <dt>Chain id</dt><dd className="mono">{system.chain_id || shortHash(null)}</dd>
            <dt>Mode changed</dt><dd className="muted">{formatWhen(system.mode_changed_at)}</dd>
          </dl>
        </Card>
      )}
    </>
  );
}
