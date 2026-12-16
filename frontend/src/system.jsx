import { createContext, useContext, useEffect, useState } from "react";
import { api } from "./api";

// System config (coordination mode, cluster settings) shared by the sidebar
// badge, the dashboard and the admin settings page.
const SystemContext = createContext(null);

export function SystemProvider({ children }) {
  const [system, setSystem] = useState(null);

  const refresh = () => api.get("/system/").then(setSystem).catch(() => setSystem(null));

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 30000); // keep the live mode indicator honest
    return () => clearInterval(timer);
  }, []);

  return <SystemContext.Provider value={{ system, refresh }}>{children}</SystemContext.Provider>;
}

export function useSystem() {
  return useContext(SystemContext);
}
