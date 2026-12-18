import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.tsx";
import { UpdateBanner } from "./components/UpdateBanner.tsx";
import { PathsBanner } from "./components/PathsBanner.tsx";
import { Tooltip } from "./components/Tooltip.tsx";
import { SITE_MODE } from "./lib/api.ts";
import "./theme.css";
import "./styles.css";
import "./skin-ids.css";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <PathsBanner />
    <UpdateBanner />
    <Tooltip />
    <App />
  </React.StrictMode>,
);

// Site build only: the operator-served copy is already local.
if (SITE_MODE && "serviceWorker" in navigator) {
  navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`).catch(() => undefined);
}
