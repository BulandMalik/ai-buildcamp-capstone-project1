// useState keeps values that re-render the screen when they change.
// useEffect runs code after the screen renders (here: the API call).
import { useEffect, useState } from "react";
// getHealth calls the backend. `type Health` is the response shape (type only, removed at build).
import { getHealth, type Health } from "./api";
// Build-time settings from frontend/.env (app title, API base URL).
import { config } from "./config";

// Phase 0 placeholder. Phase 5 adds: document sidebar, upload, chat with citations,
// and the PDF viewer with highlight overlay. Phase 6 adds diagram mode.
export function App() {
  // The /health result. null means "not loaded yet".
  const [health, setHealth] = useState<Health | null>(null);
  // The error message if the call fails. null means "no error".
  const [error, setError] = useState<string | null>(null);

  // Runs once after the first render (the empty [] at the end means "no dependencies").
  useEffect(() => {
    // Lets us cancel the request if the component goes away before it finishes.
    const ctrl = new AbortController();
    // Success: store the result. Failure: store the error message, unless the failure
    // is only our own cancellation (an aborted request is not a real error).
    getHealth(ctrl.signal).then(setHealth, (e: unknown) => {
      if (!ctrl.signal.aborted) setError(String(e));
    });
    // Cleanup: cancel the in-flight request when the component is removed. In dev,
    // StrictMode mounts the component twice, so this also cancels the first request.
    return () => ctrl.abort();
  }, []);

  return (
    <main style={{ fontFamily: "system-ui", padding: 24 }}>
      {/* Page title from VITE_APP_TITLE (default "Procurement App"). */}
      <h1>{config.appTitle}</h1>
      {/* Success state: shown only after the API answered. */}
      {health && <p>API {health.status} (v{health.version})</p>}
      {/* Error state: role="alert" lets screen readers announce it. */}
      {error && <p role="alert">API unreachable: {error}</p>}
      {/* Loading state: neither a result nor an error yet. */}
      {!health && !error && <p>Checking API…</p>}
    </main>
  );
}
