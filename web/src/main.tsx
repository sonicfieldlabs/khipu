// The stylesheets come first, so that tokens.css declares the cascade layers' order before any
// component's stylesheet (evidence.css, through HistoryPage) opens a layer (DESIGN.md §11, U8).
import "./tokens.css";
import "./style.css";
import "./harness.css";
import "./fonts/fonts.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { applyTheme, readTheme } from "./theme";

applyTheme(readTheme());
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
