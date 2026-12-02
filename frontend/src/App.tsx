import { useEffect, useState } from "react";
import { getHealth, type Health } from "./api";
import { config } from "./config";

// Phase 0 placeholder. Phase 5 adds: document sidebar, upload, chat with citations,
// and the PDF viewer with highlight overlay. Phase 6 adds diagram mode.
export function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    getHealth(ctrl.signal).then(setHealth, (e: unknown) => {
      if (!ctrl.signal.aborted) setError(String(e));
    });
    return () => ctrl.abort();
  }, []);

  return (
    <main style={{ fontFamily: "system-ui", padding: 24 }}>
      <h1>{config.appTitle}</h1>
      {health && <p>API {health.status} (v{health.version})</p>}
      {error && <p role="alert">API unreachable: {error}</p>}
      {!health && !error && <p>Checking API…</p>}
    </main>
  );
}
