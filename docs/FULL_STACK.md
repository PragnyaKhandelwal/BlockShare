# BlockShare — Full-Stack Development Report

> Course: Full Stack Development Lab (24B15CS314)
> Stack: **Django 5.1 · Django REST Framework · PostgreSQL/SQLite · HTML/CSS/JavaScript · Chart.js · Docker**

## 1. Layered architecture

```
Browser (templates + JS)        REST clients / CLI
          │  HTTPS                    │  Token auth
          ▼                           ▼
   web/ (views, forms)          api/ (DRF viewsets, serializers, OpenAPI)
          └──────────────┬────────────┘
                         ▼
                files/services.py      ← use-cases shared by UI and API
                         │
          ┌──────────────┼───────────────────────┐
          ▼              ▼                       ▼
  coordination/     storage/controller.py    accounts/wallet.py
  (pluggable        (chunking, placement,    (custodial keys)
   control plane)    replication)
          │              │
   Django DB / chain   storage nodes (TCP)
```

Django apps:

| App | Responsibility |
|---|---|
| `core` | system configuration (mode, chunk size, R), metrics, bootstrap & monitor commands |
| `accounts` | user profile with Ethereum wallet |
| `files` | files, versions, chunks, shares, transfers + the service layer |
| `storage` | storage nodes, replica locations, health samples, controller, monitor, hash ring |
| `coordination` | `Coordinator` interface, conventional + blockchain implementations, web3 client, Merkle tree |
| `api` | REST API |
| `web` | server-rendered UI |

## 2. Database schema

```
auth_user 1─1 accounts_profile(eth_address, encrypted_private_key)
auth_user 1─* files_storedfile(id uuid, chain_id bytes32, name, owner, latest_version, coordinator, on_chain, deleted)
files_storedfile 1─* files_fileversion(number, size, chunk_size, chunk_count, merkle_root, manifest_hash, author, tx_hash)
files_fileversion 1─* files_chunk(index, sha256, size)
files_storedfile 1─* files_share(user, permission, granted_by, tx_hash)
files_transfer(user, file, direction, mode, bytes, chunks, deduplicated, duration_ms, status, detail JSON)
storage_storagenode(node_id, host, port, udp_port, http_port, status, last_rtt_ms, chunk_count, peers JSON, ...)
storage_chunklocation(sha256, node)          ← replica map (content addressed, shared across files)
storage_nodehealthsample(node, ok, rtt_ms)
coordination_chaintransaction(tx_hash, contract, function, sender, user, file, block, gas_used, latency_ms, ok)
core_systemconfig(singleton: blockchain_enabled, chunk_size, replication_factor, auto_repair, contract addresses)
core_operationmetric(op, mode, duration_ms)  ← conventional vs blockchain comparison
```

## 3. Pages

| URL | Page |
|---|---|
| `/login`, `/register` | authentication (a wallet is created on registration) |
| `/` | dashboard: stats, data per node chart, recent files/transfers/transactions |
| `/files`, `/files/<id>` | my files; file detail with control-plane state, version selector, chunk map, Merkle proofs, sharing, transfer, new version, integrity report |
| `/upload` | drag & drop upload with live progress (XHR); several selected files upload one after another with per-file rows |
| `/shared-with-me` | files other users granted to me |
| `/versions` | version timeline |
| `/transfers`, `/transfers/<id>` | throughput chart, per-transfer BSP frame log |
| `/nodes` | topology (SVG), RTT chart, gossip view, node control |
| `/blockchain` | chain explorer: contracts, blocks, decoded events, wallets, gas and latency comparison |
| `/architecture` | Mermaid diagrams, mode comparison, subject mapping |
| `/settings` | admin control panel: mode switch, chunk size, R, repair, GC, chain sync |
| `/api/docs` | Swagger UI · `/admin` Django admin |

## 4. REST API (excerpt — full spec at `/api/docs/`)

| Method & path | Description |
|---|---|
| `POST /api/auth/register/` | create user (+ wallet), returns token |
| `POST /api/auth/token/` | obtain token |
| `GET /api/auth/me/` | current user (token auth) |
| `GET /api/auth/metamask/nonce/?address=0x…` | step 1 of MetaMask sign-in: challenge message to sign (`mode=link` for wallet linking, requires auth) |
| `POST /api/auth/metamask/verify/` | step 2: verify the signature, return a token (first sign-in creates the account) |
| `POST /api/auth/metamask/link/` | link the signed wallet to the caller's account (`{"unlink": true}` to unlink) |
| `GET /api/files/` | my files (from the active coordinator) |
| `POST /api/files/upload/` | multipart upload |
| `GET /api/files/{id}/` | detail incl. versions and shares |
| `GET /api/files/{id}/download/?version=n` | streamed download (`X-BlockShare-Merkle-Root` header) |
| `POST /api/files/{id}/versions/` | upload a new version |
| `POST /api/files/{id}/share/` · `/revoke/` · `/transfer-ownership/` | sharing & ownership |
| `POST /api/files/{id}/verify/` | deep integrity check |
| `GET /api/files/{id}/chunks/` | chunk map |
| `GET /api/shared-with-me/` | files shared with me |
| `GET /api/nodes/` · `POST /api/nodes/{id}/simulate/` | cluster (admin: add/remove/simulate) |
| `GET /api/transfers/` | transfer log |
| `GET/PATCH /api/system/` | mode & storage policy (PATCH = admin) |
| `POST /api/system/repair/` · `/gc/` · `/sync-chain/` | maintenance (admin) |
| `GET /api/stats/` · `GET /api/chain/` | statistics, public chain config |

Example:

```bash
TOKEN=$(curl -s -X POST -d username=alice -d password=blockshare123 http://localhost:8000/api/auth/token/ | jq -r .token)
curl -H "Authorization: Token $TOKEN" -F file=@report.pdf http://localhost:8000/api/files/upload/
curl -H "Authorization: Token $TOKEN" -H 'Content-Type: application/json' \
     -d '{"username":"bob","permission":"read"}' http://localhost:8000/api/files/<id>/share/
```

The API also serves a cross-origin SPA (e.g. a React/Vercel frontend): origins are
configured through the `CORS_ALLOWED_ORIGINS` / `CORS_ALLOWED_ORIGIN_REGEXES`
environment variables (local Vite/Next dev servers are allowed in `DEBUG`), and
MetaMask sign-in happens over the token endpoints above instead of the session,
since the SPA keeps its credentials in the `Authorization` header rather than cookies.

### MetaMask sign-in messages

Signing in and linking a wallet, on the web and over the API, use the
[EIP-4361](https://eips.ethereum.org/EIPS/eip-4361) (Sign-In with Ethereum) format, so
MetaMask can warn the user when the site asking for the signature is not the one named
in the message. Challenges are single-use, expire after 5 minutes, and are rebuilt from
stored values when the signature is checked (session on the web, database for the API).

* **Domain and URI** are the request's host, checked against `ALLOWED_HOSTS`. The default `*` accepts any host, so **list your real hostnames in production**.
* **For the API**, the `Origin` of a frontend on the CORS allowlist is used instead, because that is the page MetaMask sees. Any other origin is ignored. A `CORS_ALLOWED_ORIGIN_REGEXES` pattern must match the whole origin to count here.
* **Chain ID** is the deployed chain's, or `SIWE_DEFAULT_CHAIN_ID` (default `1`) while no contracts are deployed.

### Rate limits

Sign-in and registration are limited per client IP. Over the limit, the answer is HTTP 429 with a `Retry-After` header.

| Setting | Default | Applies to |
|---|---|---|
| `RATE_LIMIT_ENABLED` | `true` | turns every limit below on or off |
| `RATE_LIMIT_AUTH` | `5/min` | `POST /api/auth/token/` |
| `RATE_LIMIT_REGISTER` | `3/hour` | `POST /api/auth/register/` |
| `RATE_LIMIT_LOGIN` | `5/min` | failed `/login/` attempts per IP + username |
| `RATE_LIMIT_LOGIN_IP` | `20/min` | failed `/login/` attempts per IP, over all usernames |
| `RATE_LIMIT_WEB_REGISTER` | `10/hour` | `/register/` form submissions |
| `RATE_LIMIT_METAMASK` | `20/min` | MetaMask nonce and verify, web and API, counted per endpoint |
| `TRUST_X_FORWARDED_FOR` | `false` | take the client IP from `X-Forwarded-For` |

* **Behind a proxy (Render included), set `TRUST_X_FORWARDED_FOR=true`.** Otherwise all visitors share the proxy's IP, and its limits. Only the rightmost entry is used, the one added by the proxy that connects to Django, because clients can forge the others. With several proxies in a row that entry may be another proxy, so check that it is the visitor's address. Leave the setting off when clients can reach Django directly.
* **Counters live in Django's cache**, which is per process by default. With `WEB_WORKERS` above 1, each worker counts separately unless you configure a shared cache.

## 5. Engineering practices

* **Service layer** — UI and API call the same functions (`files/services.py`), so behaviour is identical.
* **Strategy pattern** — `get_coordinator()` returns `ConventionalCoordinator` or `BlockchainCoordinator`; nothing else changes when the mode flips.
* **Streaming** — uploads are spooled to disk by Django and chunked; downloads use `StreamingHttpResponse` with parallel prefetch; memory stays bounded.
* **Security** — CSRF protection, password validation, session + token auth, per-file authorization on every request, admin-only operations, wallet keys encrypted at rest, HMAC-authenticated node protocol, read-only RPC proxy, `DEBUG=false` and secure cookies in production.
* **Configuration** via environment variables (12-factor); Postgres via `DATABASE_URL`.
* **Tests** — 24 Python tests (`python manage.py test tests`) + 10 contract tests; GitHub Actions CI runs contracts, backend (against a real Hardhat chain) and the Docker build.
* **Deployment** — Dockerfile (all-in-one with supervisord), docker-compose (7 containers on a private network), Render blueprint.

## 6. Standalone frontend (React SPA)

The UI also exists as a decoupled single-page app in [`frontend/`](../frontend) — React 18 + Vite + React Router — which consumes the REST API above with `Authorization: Token` headers instead of sessions. It proves the API is a complete, UI-independent contract: every page the server-rendered templates offer is available cross-origin.

| Route | Page |
|---|---|
| `/login`, `/register` | token login, registration, sign in with MetaMask (`personal_sign` the nonce message from `/api/auth/metamask/nonce/`) |
| `/` | dashboard: stats, mode indicator, recent files and transfers |
| `/files`, `/files/<id>` | file list; detail with chunk map, Merkle verify, versions/restore, share/revoke with expiry, rename, transfer |
| `/upload` | drag & drop upload with live XHR progress and cancel |
| `/shared` | files other users granted to me |
| `/nodes` | storage node status and cluster refresh |
| `/chain` | chain explorer: contracts, wallet balances, transaction log |
| `/admin-panel` | admin control panel: mode switch, repair, GC, chain sync |

Local development:

```bash
cd frontend && npm install && npm run dev   # Vite on :5173, /api proxied to Django :8000
```

In production the SPA is deployed on **Vercel** (`frontend/vercel.json` holds the SPA rewrite and immutable asset caching). Set `VITE_API_URL` to the backend URL and allow that origin on the Django side with `CORS_ALLOWED_ORIGINS` / `CORS_ALLOWED_ORIGIN_REGEXES` (see `.env.example`). Theme preference is shared with the server-rendered UI via the same localStorage key, so the two frontends feel like one app.
