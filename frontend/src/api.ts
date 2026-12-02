// Thin API client. All backend calls go through here (one place for base URL, errors
// and the application transaction id).
//
// app_tid: one id per user action, sent as `X-App-Tid` and as a W3C `traceparent`, so
// the API, worker, Postgres, Langfuse and (later) OpenTelemetry all use it as the
// trace id. The API echoes it back; errors show it so a user can report it.
import { config } from "./config";

export type Health = { status: string; version: string };

export const APP_TID_HEADER = "X-App-Tid";

function hex(bytes: number): string {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** 32 lowercase hex characters: a valid W3C trace id. */
export function newAppTid(): string {
  const tid = hex(16);
  return /^0+$/.test(tid) ? newAppTid() : tid;
}

export function traceparent(appTid: string): string {
  return `00-${appTid}-${hex(8)}-01`;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly appTid: string,
  ) {
    super(`${message} (status ${status}, ref ${appTid})`);
  }
}

/** URL for an API path such as "/health" (base from VITE_API_BASE_URL, default /api). */
export function apiUrl(path: string): string {
  return `${config.apiBaseUrl}${path.startsWith("/") ? path : `/${path}`}`;
}

/** fetch() with app_tid headers. Pass `appTid` to group several calls into one action. */
export async function apiFetch(
  path: string,
  init: RequestInit & { appTid?: string } = {},
): Promise<Response> {
  const { appTid = newAppTid(), headers, ...rest } = init;
  const merged = new Headers(headers);
  merged.set(APP_TID_HEADER, appTid);
  merged.set("traceparent", traceparent(appTid));
  const res = await fetch(path, { ...rest, headers: merged });
  if (!res.ok) throw new ApiError(`${path} failed`, res.status, appTid);
  return res;
}

export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const res = await apiFetch(apiUrl("/health"), { signal });
  return (await res.json()) as Health;
}
