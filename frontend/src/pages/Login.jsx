import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { API_URL, api, getToken, setToken } from "../api";
import { hasMetaMask, personalSign, requestAccounts } from "../metamask.js";
import { ErrorText, Field } from "../ui.jsx";

// Sign in with a username/password token, or with MetaMask through the
// two-step nonce/sign challenge the backend exposes at /api/auth/metamask/.
export default function Login() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { login } = useAuthSafe();
  const navigate = useNavigate();
  const location = useLocation();

  const go = () => navigate(location.state?.from || "/", { replace: true });

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const { token } = await api.post("/auth/token/", { username, password });
      setToken(token);
      login(token, await api.get("/auth/me/"));
      go();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const loginWithMetaMask = async () => {
    setError("");
    setBusy(true);
    try {
      const address = await requestAccounts();
      const challenge = await api.get(`/auth/metamask/nonce/?address=${encodeURIComponent(address)}`);
      const signature = await personalSign(address, challenge.message);
      const data = await api.post("/auth/metamask/verify/", { address, signature });
      setToken(data.token);
      login(data.token, {
        id: data.id, username: data.username, email: data.email,
        is_staff: data.is_staff, eth_address: data.custodial_address,
      });
      go();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <h1>🧱 BlockShare</h1>
        <p className="sub">Distributed, chunked, verifiable file storage.</p>
        <ErrorText>{error}</ErrorText>
        <Field label="Username">
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required />
        </Field>
        <Field label="Password">
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </Field>
        <button className="btn" style={{ width: "100%" }} disabled={busy}>Sign in</button>
        {hasMetaMask() && (
          <>
            <div className="center muted" style={{ margin: "14px 0 6px" }}>or</div>
            <button type="button" className="btn secondary" style={{ width: "100%" }} disabled={busy} onClick={loginWithMetaMask}>
              {busy ? "Waiting…" : "🦊 Sign in with MetaMask"}
            </button>
          </>
        )}
        <p className="auth-alt">
          No account? <Link to="/register">Register</Link> — or sign in with MetaMask to create one automatically.
        </p>
      </form>
    </div>
  );
}

// useAuth, guarded so the page also renders standalone (tests, storybook-style use).
import { useAuth } from "../auth.jsx";
function useAuthSafe() {
  try {
    return useAuth() || { login: () => {} };
  } catch {
    return { login: () => {} };
  }
}

void API_URL; void getToken; // referenced by tests/tools that import this module
