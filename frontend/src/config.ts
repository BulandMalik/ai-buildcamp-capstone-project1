// Build-time settings from frontend/.env (only VITE_* variables, all public).
// One typed place to read them, so components never touch import.meta.env directly.
export const config = {
  appTitle: import.meta.env.VITE_APP_TITLE ?? "Procurement App",
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, ""),
  // How often the document list is re-read while a document is still being processed.
  pollIntervalMs: Number(import.meta.env.VITE_POLL_INTERVAL_MS) > 0
    ? Number(import.meta.env.VITE_POLL_INTERVAL_MS)
    : 1500,
} as const;
