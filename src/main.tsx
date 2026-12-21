import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ErrorBoundary } from "./components";
import "./styles.css";

// Disable default WebView2 browser context menu (Back / Refresh / Save as / Print) in production.
if (!import.meta.env.DEV) {
  document.addEventListener("contextmenu", event => {
    event.preventDefault();
  });
}

// Prevent accidental WebView2 file navigation when dragging files onto the window.
window.addEventListener("dragover", event => event.preventDefault());
window.addEventListener("drop", event => event.preventDefault());

createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    <App />
  </ErrorBoundary>,
);
