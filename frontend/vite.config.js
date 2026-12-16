import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server port matches the CORS defaults in blockshare/settings.py (5173).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // Convenience for local development; set VITE_API_URL instead to exercise
      // the real cross-origin CORS path end to end.
      "/api": "http://127.0.0.1:8000",
    },
  },
});
