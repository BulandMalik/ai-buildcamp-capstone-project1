// Build-time settings from frontend/.env (only VITE_* variables, all public).
// One typed place to read them, so components never touch import.meta.env directly.
export const config = {
  appTitle: import.meta.env.VITE_APP_TITLE ?? "Procurement App",
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, ""),
} as const;
