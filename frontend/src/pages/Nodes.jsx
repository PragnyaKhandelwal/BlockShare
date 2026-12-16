import { useEffect, useState } from "react";
import { api, formatBytes, formatWhen } from "../api";
import { useAuth } from "../auth.jsx";
import { Badge, Card, ErrorText, ModeBadge, Spinner, StatusBadge } from "../ui.jsx";

// Cluster topology: node list from /api/nodes/ with an admin-only refresh.
// (Fault injection lives in the Django admin UI; this page stays read-only.)
export default function Nodes() {
  const { user } = useAuth();
  const [nodes, setNodes] = useState(null);
  const [error, setError] = useState("");

  const load = () => api.get("/nodes/").then(setNodes).catch((e) => setError(e.message));
  useEffect(() => {
    load();
    const timer = setInterval(load, 10000); // live-ish view of the gossip state
    return () => clearInterval(timer);
  }, []);

  const refresh = async () => {
    setError("");
    try {
      setNodes(await api.post("/nodes/refresh/"));
    } catch (e) {
      setError(e.message);
    }
  };

  return (
    <>
      <div className="page-head">
        <h1>Storage nodes</h1>
        <div className="spacer" />
        {user.is_staff && <button className="btn secondary" onClick={refresh}>Ping all nodes</button>}
      </div>
      <ErrorText>{error}</ErrorText>
      <Card title="Cluster topology">
        {!nodes ? (
          <Spinner />
        ) : !nodes.length ? (
          <p className="empty">No storage nodes are registered yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Node</th><th>Endpoint</th><th>Status</th><th>RTT</th>
                  <th>Chunks</th><th>Bytes</th><th>Peers</th><th>Last seen</th>
                </tr>
              </thead>
              <tbody>
                {nodes.map((n) => (
                  <tr key={n.id}>
                    <td className="mono">{n.node_id}</td>
                    <td className="mono muted">{n.endpoint}</td>
                    <td>
                      <StatusBadge status={n.status} />
                      {n.simulated_failure && <> <Badge kind="warn">simulated</Badge></>}
                    </td>
                    <td className="mono">{n.last_rtt_ms == null ? "—" : `${n.last_rtt_ms} ms`}</td>
                    <td className="mono">{n.chunk_count}</td>
                    <td>{formatBytes(n.bytes_used)}</td>
                    <td className="mono">{n.peers}</td>
                    <td className="muted">{formatWhen(n.last_seen)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="What am I looking at?">
        <p className="empty" style={{ paddingTop: 0 }}>
          Each node serves chunks over the BSP/1 protocol and gossips its state over UDP.
          Files are split into 1&nbsp;MB chunks, content-addressed by SHA-256 and placed on a
          consistent-hash ring; {`replicas`} spread across the nodes shown above.
          Status is refreshed from the live gossip table every 10 seconds.
        </p>
      </Card>
      <div style={{ display: "none" }}><ModeBadge mode="conventional" /></div>
    </>
  );
}
