import { useEffect, useState } from "react";
import { getHealth, type Health } from "../api";
import { Badge } from "./Badge";

/** API status in the header: the Phase 0 health check, kept as a small badge. */
export function HealthBadge() {
  const [health, setHealth] = useState<Health | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const ctrl = new AbortController();
    getHealth(ctrl.signal).then(setHealth, () => {
      if (!ctrl.signal.aborted) setFailed(true);
    });
    return () => ctrl.abort();
  }, []);

  if (failed) return <Badge tone="bad">API unreachable</Badge>;
  if (!health) return <Badge>Checking API…</Badge>;
  return (
    <Badge tone="good">
      API {health.status} (v{health.version})
    </Badge>
  );
}
