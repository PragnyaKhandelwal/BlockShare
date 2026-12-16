// App shell: routes plus the persistent sidebar. Every page but Login and
// Register is behind <RequireAuth>, which redirects to /login while keeping
// the originally requested path.
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "./auth.jsx";
import { useSystem } from "./system.jsx";
import { useTheme } from "./theme.jsx";
import { ModeBadge } from "./ui.jsx";
import Login from "./pages/Login.jsx";
import Register from "./pages/Register.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Files from "./pages/Files.jsx";
import Upload from "./pages/Upload.jsx";
import FileDetail from "./pages/FileDetail.jsx";
import Nodes from "./pages/Nodes.jsx";
import Chain from "./pages/Chain.jsx";
import Admin from "./pages/Admin.jsx";

function Logo() {
  return (
    <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="#4f46e5" />
      <path d="M9 10h14v3H9zm0 5h14v3H9zm0 5h9v3H9z" fill="white" />
    </svg>
  );
}

function RequireAuth({ children, admin = false }) {
  const { user, ready } = useAuth();
  const location = useLocation();
  if (!ready) return null;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (admin && !user.is_staff) return <Navigate to="/" replace />;
  return children;
}

export default function App() {
  const { user, logout } = useAuth();
  const { system } = useSystem();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();

  if (!user) {
    return (
      <Routes>
        <Route path="/register" element={<Register />} />
        <Route path="*" element={<Login />} />
      </Routes>
    );
  }

  const nav = ({ isActive }) => `nav${isActive ? " active" : ""}`;

  return (
    <div className="app">
      <aside className="side">
        <NavLink to="/" className="side-logo"><Logo /> BlockShare</NavLink>
        <NavLink to="/" end className={nav}>Dashboard</NavLink>
        <NavLink to="/files" className={nav}>My files</NavLink>
        <NavLink to="/shared" className={nav}>Shared with me</NavLink>
        <NavLink to="/upload" className={nav}>Upload</NavLink>
        <NavLink to="/nodes" className={nav}>Storage nodes</NavLink>
        <NavLink to="/chain" className={nav}>Chain explorer</NavLink>
        {user.is_staff && <NavLink to="/admin-panel" className={nav}>Admin</NavLink>}
        <div className="spacer" />
        <button className="theme-toggle" onClick={toggle} title="Toggle light/dark theme">
          {theme === "light" ? "🌙" : "☀"}
        </button>
        <div className="side-user">
          <b>{user.username}</b>
          {user.eth_address}
          <div style={{ marginTop: 8 }}>
            <button
              className="btn ghost"
              onClick={() => { logout(); navigate("/login"); }}
              style={{ color: "var(--side-ink)", borderColor: "var(--side-line)" }}
            >
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<RequireAuth><Dashboard /></RequireAuth>} />
          <Route path="/files" element={<RequireAuth><Files shared={false} /></RequireAuth>} />
          <Route path="/shared" element={<RequireAuth><Files shared /></RequireAuth>} />
          <Route path="/upload" element={<RequireAuth><Upload /></RequireAuth>} />
          <Route path="/files/:id" element={<RequireAuth><FileDetail /></RequireAuth>} />
          <Route path="/nodes" element={<RequireAuth><Nodes /></RequireAuth>} />
          <Route path="/chain" element={<RequireAuth><Chain /></RequireAuth>} />
          <Route path="/admin-panel" element={<RequireAuth admin><Admin /></RequireAuth>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      {system && <div style={{ display: "none" }}><ModeBadge mode={system.mode} /></div>}
    </div>
  );
}
