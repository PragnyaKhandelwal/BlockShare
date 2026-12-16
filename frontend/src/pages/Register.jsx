import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth.jsx";
import { ErrorText, Field } from "../ui.jsx";

// Create an account (the backend mints the custodial wallet) and sign in.
export default function Register() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [form, setForm] = useState({ username: "", email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const user = await api.post("/auth/register/", {
        username: form.username,
        email: form.email || undefined,
        password: form.password,
      });
      login(user.token, {
        id: user.id, username: user.username, email: user.email,
        is_staff: user.is_staff, eth_address: user.eth_address,
      });
      navigate(location.state?.from || "/", { replace: true });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <h1>🧱 Create your account</h1>
        <p className="sub">A custodial wallet is created for you automatically.</p>
        <ErrorText>{error}</ErrorText>
        <Field label="Username">
          <input value={form.username} onChange={set("username")} autoFocus autoComplete="username" required />
        </Field>
        <Field label="Email (optional)">
          <input type="email" value={form.email} onChange={set("email")} autoComplete="email" />
        </Field>
        <Field label="Password" hint="At least 8 characters.">
          <input type="password" value={form.password} onChange={set("password")} autoComplete="new-password" required />
        </Field>
        <button className="btn" style={{ width: "100%" }} disabled={busy}>
          {busy ? "Creating…" : "Create account"}
        </button>
        <p className="auth-alt">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      </form>
    </div>
  );
}
