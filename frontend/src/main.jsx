import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.jsx";
import { AuthProvider } from "./auth.jsx";
import { SystemProvider } from "./system.jsx";
import { ThemeProvider } from "./theme.jsx";
import "./styles.css";
import "./components.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <ThemeProvider>
      <AuthProvider>
        <SystemProvider>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </SystemProvider>
      </AuthProvider>
    </ThemeProvider>
  </React.StrictMode>
);
