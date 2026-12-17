import { useEffect, useState } from "react";
import { api, formatBytes, formatWhen } from "../api";
import { useSystem } from "../system.jsx";
import { Badge, Card, ErrorText, Field, ModeBadge, Spinner, Stat } from "../ui.jsx";

// Admin control panel: switch coordination mode, run maintenance tasks and
// watch the conventional-vs-blockchain latency comparison.
export default function Admin() {
  const { system, reload } = useSystem();
  const [stats, setStats] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");

  const load = () => api.get("/stats/").then(setStats).catch(() => setStats(null));
  useEffect(() => {
    load();
  }, []);

  const run = async (label, fn) => {
    setError("");
    setOk("");
    setBusy(label);
    try {
      const result = await fn();
      setOk(`${label}: ${JSON.stringify(result)}`);
      await reload();
      load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  if (!system) return <Spinner />;

  return (
    <>
      <div className="page-head">
        <h1>Admin</h1>
        <div className="spacer" />
        <ModeBadge mode={system.mode} />
      </div>
      <ErrorText>{error}</ErrorText>
      {ok && <p className="form-ok mono">{ok}</p>}

      <Card title="Coordination mode">
        <p className="empty" style={{ paddingTop: 0 }}>
          Both coordinators serve the same data plane; switching re-anchors state on demand.
        </p>
        <div className="pill-row">
          <button
            className="btn secondary"
            disabled={busy !== "" || !system.blockchain_enabled}
            onClick={() => run("Switch to conventional mode", () => api.patch("/system/", { blockchain_enabled: false }))}
          >
            ▦ Conventional (Django + database)
          </button>
          <button
            className="btn secondary"
            disabled={busy !== "" || system.blockchain_enabled}
            onClick={() => run("Switch to blockchain mode", () => api.patch("/system/", { blockchain_enabled: true }))}
          >
            ⛓ Blockchain (smart contracts)
          </button>
        </div>
        <dl className="kv">
          <dt>Current mode</dt><dd><ModeBadge mode={system.mode} /></dd>
          <dt>Blockchain available</dt><dd>{system.blockchain_enabled ? "yes" : "no"}</dd>
          <dt>Mode changed</dt><dd className="muted">{formatWhen(system.mode_changed_at)}</dd>
          <dt>FileRegistry</dt><dd className="mono muted">{system.file_registry_address || "not deployed"}</dd>
          <dt>FileSharing</dt><dd className="mono muted">{system.file_sharing_address || "not deployed"}</dd>
          <dt>NodeRegistry</dt><dd className="mono muted">{system.node_registry_address || "not deployed"}</dd>
        </dl>
      </Card>

      <Card title="Data plane settings">
        <div className="form-row">
          <Field label="Chunk size" hint="bytes">
            <input
              type="number"
              min={262144}
              step={262144}
              defaultValue={system.chunk_size}
              onBlur={(e) => Number(e.target.value) !== system.chunk_size
                && run("Set chunk size", () => api.patch("/system/", { chunk_size: Number(e.target.value) }))}
            />
          </Field>
          <Field label="Replication factor">
            <input
              type="number"
              min={1}
              max={5}
              defaultValue={system.replication_factor}
              onBlur={(e) => Number(e.target.value) !== system.replication_factor
                && run("Set replication factor", () => api.patch("/system/", { replication_factor: Number(e.target.value) }))}
            />
          </Field>
          <Field label="Auto repair">
            <select
              defaultValue={String(system.auto_repair)}
              onChange={(e) => run("Toggle auto repair", () => api.patch("/system/", { auto_repair: e.target.value === "true" }))}
            >
              <option value="true">on</option>
              <option value="false">off</option>
            </select>
          </Field>
        </div>
        <p className="muted" style={{ fontSize: 12.5 }}>
          Chunk size: {formatBytes(system.chunk_size)} · replicas per chunk: {system.replication_factor} ·
          auto repair {system.auto_repair ? "on" : "off"}.
          Changes apply to new uploads only.
        </p>
      </Card>

      <Card title="Maintenance">
        <div className="pill-row">
          <button
            className="btn secondary"
            disabled={busy !== ""}
            onClick={() => run("Replica repair", () => api.post("/system/repair/"))}
          >
            {busy === "Replica repair" ? <span className="spin" /> : "⟳"} Repair replicas
          </button>
          <button
            className="btn secondary"
            disabled={busy !== ""}
            onClick={() => run("Sync chain", () => api.post("/system/sync-chain/"))}
          >
            {busy === "Sync chain" ? <span className="spin" /> : "⛓"} Sync chain state
          </button>
          <button
            className="btn secondary"
            disabled={busy !== ""}
            onClick={() => run("Garbage collect", () => api.post("/system/gc/"))}
          >
            {busy === "Garbage collect" ? <span className="spin" /> : "✦"} Garbage collect
          </button>
        </div>
        <p className="empty" style={{ paddingTop: 0 }}>
          <b>Repair replicas</b> re-uploads chunks whose replica count dropped below the target
          (e.g. after a node failure). <b>Sync chain state</b> re-anchors files and grants that
          changed while the chain was off. <b>Garbage collect</b> drops chunks no live version
          references anymore; freshly written ones are kept for a grace period, as their
          upload may still be in progress.
        </p>
      </Card>

      {stats && (
        <>
          <div className="stats">
            <Stat label="Files stored" value={stats.files} />
            <Stat label="Nodes up" value={`${stats.nodes_up}/${stats.nodes_total}`} />
            <Stat label="Stored bytes" value={formatBytes(stats.stored_bytes)} sub="incl. replicas" />
            <Stat label="Chain transactions" value={stats.chain_transactions} />
          </div>

          <Card title="Operation latency — conventional vs blockchain">
            {!stats.latency_by_mode.length ? (
              <p className="empty">No operation metrics recorded yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Operation</th><th>Mode</th><th>Avg latency</th><th>Calls</th></tr></thead>
                  <tbody>
                    {stats.latency_by_mode.map((m) => (
                      <tr key={`${m.op}-${m.mode}`}>
                        <td><span className="mono">{m.op}</span></td>
                        <td><ModeBadge mode={m.mode} /></td>
                        <td className="mono">{Math.round(m.avg_ms)} ms</td>
                        <td className="mono">{m.n}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {!!stats.gas_by_function.length && (
            <Card title="Average gas by contract function">
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Function</th><th>Calls</th><th>Avg gas</th></tr></thead>
                  <tbody>
                    {stats.gas_by_function.map((g) => (
                      <tr key={g.function}>
                        <td><span className="mono">{g.function}</span></td>
                        <td className="mono">{g.n}</td>
                        <td className="mono">{Number(Math.round(g.avg_gas)).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
        </>
      )}
    </>
  );
}
