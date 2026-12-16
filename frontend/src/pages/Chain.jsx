import { useEffect, useState } from "react";
import { api, formatWhen, shortHash } from "../api";
import { Badge, Card, ErrorText, ModeBadge, Spinner, Stat } from "../ui.jsx";

// Chain explorer: JSON mirror of the server-rendered /blockchain/ page.
// When no chain is reachable the page degrades to the transaction log only.
export default function Chain() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.get("/blockchain/").then(setData).catch((e) => setError(e.message));
  }, []);

  return (
    <>
      <div className="page-head">
        <h1>Chain explorer</h1>
        <div className="spacer" />
        {data && <ModeBadge mode={data.mode} />}
        {data && (
          <Badge kind={data.connected ? "ok" : "warn"}>
            {data.connected ? `chain id ${data.chain_id}` : "chain offline"}
          </Badge>
        )}
      </div>
      <ErrorText>{error}</ErrorText>
      {!data ? (
        <Spinner />
      ) : (
        <>
          {!data.connected ? (
            <Card title="Chain unreachable">
              <p className="empty" style={{ paddingTop: 0 }}>
                No node answered at the configured RPC URL — BlockShare is running in
                conventional mode and the data plane keeps serving files. Start a chain
                (<code>python scripts/dev.py</code>) to see live blocks and wallet balances.
                {data.error && <><br />Details: <span className="mono">{data.error}</span></>}
              </p>
            </Card>
          ) : (
            <>
              <div className="stats">
                <Stat label="Latest block" value={`#${data.latest}`} sub={data.client} />
                <Stat label="Chain id" value={data.chain_id} sub="hardhat dev chain" />
                <Stat label="Wallets" value={data.wallets.length} sub="custodial + MetaMask" />
                <Stat
                  label="My balance"
                  value={`${(data.wallets.find((w) => w.is_me) || {}).balance_eth ?? "—"} ETH`}
                  sub="custodial wallet"
                />
              </div>
              <Card title="Latest blocks">
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr><th>Block</th><th>Hash</th><th>Txs</th><th>Gas used</th><th>Mined</th></tr>
                    </thead>
                    <tbody>
                      {data.blocks.map((b) => (
                        <tr key={b.number}>
                          <td className="mono">#{b.number}</td>
                          <td className="mono muted">{shortHash(b.hash)}</td>
                          <td className="mono">{b.txs}</td>
                          <td className="mono">{Number(b.gas).toLocaleString()}</td>
                          <td className="muted">{formatWhen(new Date(b.ts * 1000).toISOString())}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
              <Card title="Wallet balances">
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>User</th><th>Custodial address</th><th>Balance</th></tr></thead>
                    <tbody>
                      {data.wallets.map((w) => (
                        <tr key={w.address} style={w.is_me ? { background: "var(--accent-soft)" } : undefined}>
                          <td>{w.user}{w.is_me && <> <Badge kind="chain">you</Badge></>}</td>
                          <td className="mono muted">{shortHash(w.address)}</td>
                          <td className="mono">{w.balance_eth} ETH</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            </>
          )}

          <Card title={`Recent chain transactions (last ${data.transactions.length})`}>
            {!data.transactions.length ? (
              <p className="empty">No signed transactions yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th>Tx hash</th><th>Contract</th><th>Function</th><th>User</th><th>File</th><th>Block</th><th>Gas</th><th>When</th></tr>
                  </thead>
                  <tbody>
                    {data.transactions.map((t) => (
                      <tr key={t.tx_hash + t.created_at}>
                        <td><span className="mono muted">{shortHash(t.tx_hash)}</span></td>
                        <td><span className="mono muted">{t.contract}</span></td>
                        <td><span className="mono">{t.function}</span></td>
                        <td>{t.user || "—"}</td>
                        <td>{t.file || "—"}</td>
                        <td className="mono">{t.block_number || "—"}</td>
                        <td className="mono">{t.gas_used ? Number(t.gas_used).toLocaleString() : "—"}</td>
                        <td className="muted">{formatWhen(t.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {!!data.gas_by_function.length && (
            <Card title="Gas & latency by function">
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Function</th><th>Calls</th><th>Avg gas</th><th>Avg latency</th></tr></thead>
                  <tbody>
                    {data.gas_by_function.map((g) => (
                      <tr key={g.function}>
                        <td><span className="mono">{g.function}</span></td>
                        <td className="mono">{g.n}</td>
                        <td className="mono">{Number(Math.round(g.avg_gas)).toLocaleString()}</td>
                        <td className="mono">{Math.round(g.avg_latency_ms)} ms</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          <Card title="Contracts">
            <dl className="kv">
              {Object.entries(data.contracts || {}).map(([name, addr]) => (
                <span key={name} style={{ display: "contents" }}>
                  <dt>{name}</dt><dd className="mono muted">{addr || "not deployed"}</dd>
                </span>
              ))}
            </dl>
          </Card>
        </>
      )}
    </>
  );
}
