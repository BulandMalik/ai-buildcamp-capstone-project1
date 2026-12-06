// Thin API client. All backend calls go through here (one place for base URL, errors
// and the application transaction id).
//
// app_tid: one id per user action, sent as `X-App-Tid` and as a W3C `traceparent`, so
// the API, worker, Postgres, Langfuse and (later) OpenTelemetry all use it as the
// trace id. The API echoes it back; errors show it so a user can report it.
import { config } from "../config";

// Shape of the backend's /health response.
export type Health = { status: string; version: string };

// Header name the backend reads to tie a request to one user action.
export const APP_TID_HEADER = "X-App-Tid";

// Returns `bytes` random bytes as a hex string (each byte becomes 2 characters).
function hex(bytes: number): string {
  // Fill an array with cryptographically secure random values (not Math.random).
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  // Turn each byte into 2 hex digits ("0a", "ff", ...) and join them.
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** 32 lowercase hex characters: a valid W3C trace id. */
export function newAppTid(): string {
  // 16 random bytes = 32 hex characters.
  const tid = hex(16);
  // An all-zero trace id is invalid in the W3C spec, so generate another one.
  return /^0+$/.test(tid) ? newAppTid() : tid;
}

// Builds the W3C `traceparent` header: version-traceid-spanid-flags.
export function traceparent(appTid: string): string {
  // "00" = version, appTid = trace id, hex(8) = a new random span id (16 characters),
  // "01" = flag meaning "this trace is sampled (recorded)".
  return `00-${appTid}-${hex(8)}-01`;
}

// Error thrown when the API answers with a non-2xx status.
export class ApiError extends Error {
  constructor(
    message: string,
    // `readonly` in a constructor parameter makes it a public field of the same name.
    readonly status: number,
    readonly appTid: string,
    // The backend's `detail` text when it sent a plain string (what a user can act on).
    readonly detail?: string,
  ) {
    // The message includes status and ref (the app_tid) so a user can report it.
    super(`${message} (status ${status}, ref ${appTid})`);
  }
}

/** The user-facing text of any error, plus the ref (app_tid) when the API gave one. */
export function describeError(error: unknown): { message: string; appTid?: string } {
  if (error instanceof ApiError) {
    return { message: error.detail ?? `Request failed (status ${error.status})`, appTid: error.appTid };
  }
  return { message: error instanceof Error ? error.message : String(error) };
}

// FastAPI sends `{"detail": "text"}` for our own errors (a list for validation errors).
async function readDetail(res: Response): Promise<string | undefined> {
  try {
    const body: unknown = await res.json();
    const detail = (body as { detail?: unknown } | null)?.detail;
    return typeof detail === "string" ? detail : undefined;
  } catch {
    return undefined; // not JSON (for example an nginx error page)
  }
}

/** URL for an API path such as "/health" (base from VITE_API_BASE_URL, default /api). */
export function apiUrl(path: string): string {
  // Base URL + path, adding a leading "/" to the path if it is missing.
  return `${config.apiBaseUrl}${path.startsWith("/") ? path : `/${path}`}`;
}

/** fetch() with app_tid headers. Pass `appTid` to group several calls into one action. */
export async function apiFetch(
  path: string,
  init: RequestInit & { appTid?: string } = {},
): Promise<Response> {
  // Use the caller's appTid if given (to group calls), otherwise make a new one.
  // `headers` is pulled out so we can merge it; `rest` is every other fetch option.
  const { appTid = newAppTid(), headers, ...rest } = init;
  // Start from the caller's headers, then add the tracing headers.
  const merged = new Headers(headers);
  merged.set(APP_TID_HEADER, appTid);
  merged.set("traceparent", traceparent(appTid));
  // Make the real request with the merged headers.
  const res = await fetch(path, { ...rest, headers: merged });
  // fetch() does not throw on 4xx/5xx, so turn them into an ApiError ourselves.
  if (!res.ok) throw new ApiError(`${path} failed`, res.status, appTid, await readDetail(res));
  return res;
}

// Calls GET /health. `signal` lets the caller cancel the request (see App.tsx).
export async function getHealth(signal?: AbortSignal): Promise<Health> {
  // apiUrl builds the full path, apiFetch adds the tracing headers and checks the status.
  const res = await apiFetch(apiUrl("/health"), { signal });
  // Parse the JSON body. The cast trusts the backend's shape; there is no runtime check.
  return (await res.json()) as Health;
}
