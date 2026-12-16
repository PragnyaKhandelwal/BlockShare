// Thin fetch wrapper around the BlockShare DRF backend.
// The token lives in localStorage; every request carries it in the
// Authorization header (the SPA never relies on cookies, so CSRF is moot).
const RAW_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
export const API_URL = RAW_URL;

const TOKEN_KEY = "blockshare.token";
const USER_KEY = "blockshare.user";

export class ApiError extends Error {
  constructor(detail, status) {
    super(detail);
    this.status = status;
  }
}

async function request(method, path, { body, file, signal, raw } = {}) {
  const headers = {};
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Token ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(API_URL + "/api" + path, {
    method, headers, signal,
    body: file !== undefined ? file : body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (raw) return res; // binary downloads carry the token header, so plain <a href> would 401

  let data = null;
  try { data = await res.json(); } catch { /* non-JSON (downloads, errors) */ }
  if (!res.ok) {
    throw new ApiError(extractDetail(data) || res.statusText, res.status);
  }
  return data;
}

// DRF errors come as {"detail": "..."} or {"field": ["msg", ...]} — flatten to a sentence.
function extractDetail(data) {
  if (!data) return "";
  if (typeof data === "string") return data;
  if (typeof data.detail === "string") return data.detail;
  const first = Object.values(data)[0];
  return Array.isArray(first) ? first.join(" ") : typeof first === "string" ? first : "";
}

export const api = {
  get: (path, opts) => request("GET", path, opts),
  post: (path, body) => request("POST", path, { body }),
  patch: (path, body) => request("PATCH", path, { body }),
  delete: (path) => request("DELETE", path),
  upload: (path, formData) => request("POST", path, { body: undefined, file: formData }),
};

// -- auth helpers --------------------------------------------------------
export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}
export const saveToken = setToken;
export const clearToken = () => setToken(null);
export const getToken = () => localStorage.getItem(TOKEN_KEY);

// -- formatting ----------------------------------------------------------
export function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let n = Number(bytes), i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n < 10 && i > 0 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

export function formatWhen(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function shortHash(hash) {
  return typeof hash === "string" && hash.length > 14 ? `${hash.slice(0, 8)}…${hash.slice(-6)}` : hash || "—";
}
