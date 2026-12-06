// Enforces the frontend rules of AGENTS.md as a test, so `npm test`, `make ai-test` and CI
// fail when a rule is broken:
//  - a feature never imports another feature (they talk through shared/events);
//  - shared/ imports no feature;
//  - only App.tsx imports features, and only their index.ts;
//  - fetch( only in shared/api.ts, import.meta.env only in config.ts;
//  - no dangerouslySetInnerHTML (answers and PDF text are rendered as text).
import { expect, test } from "vitest";

/** File path relative to src/ ("features/library/api.ts") -> source text. */
export type Sources = Record<string, string>;

function stripComments(code: string): string {
  return code.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:])\/\/.*$/gm, "$1");
}

function importsOf(code: string): string[] {
  const specs: string[] = [];
  const pattern = /(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)["']([^"']+)["']/g;
  for (const match of stripComments(code).matchAll(pattern)) specs.push(match[1]);
  return specs;
}

/** Resolves a relative import to a path inside src/ ("" when it is a package import). */
function resolveImport(from: string, spec: string): string {
  if (!spec.startsWith(".")) return "";
  const parts = from.split("/").slice(0, -1);
  for (const part of spec.split("/")) {
    if (part === "..") parts.pop();
    else if (part !== ".") parts.push(part);
  }
  return parts.join("/");
}

const featureOf = (path: string): string | null => /^features\/([^/]+)(\/|$)/.exec(path)?.[1] ?? null;
const isTest = (file: string): boolean => /\.test\.tsx?$/.test(file);

/** Every rule violation in `files`, as readable lines. Empty means the tree is fine. */
export function violations(files: Sources): string[] {
  const found: string[] = [];
  for (const [file, source] of Object.entries(files)) {
    const own = featureOf(file);
    for (const spec of importsOf(source)) {
      const target = resolveImport(file, spec);
      const other = featureOf(target);
      if (other === null) continue;
      if (own !== null) {
        if (other !== own) found.push(`${file} imports feature "${other}" (${spec}); use shared/events`);
      } else if (file.startsWith("shared/")) {
        found.push(`${file} imports feature "${other}" (${spec}); shared must not know features`);
      } else if (file !== "App.tsx" && !isTest(file)) {
        found.push(`${file} imports feature "${other}" (${spec}); only App.tsx may`);
      } else if (!/^features\/[^/]+(\/index)?(\.tsx?)?$/.test(target)) {
        found.push(`${file} imports ${spec}; import a feature only through its index.ts`);
      }
    }
    if (isTest(file)) continue;
    const code = stripComments(source);
    if (/\bfetch\s*\(/.test(code) && file !== "shared/api.ts") {
      found.push(`${file} calls fetch(); use apiFetch from shared/api`);
    }
    if (/import\.meta\.env/.test(code) && file !== "config.ts") {
      found.push(`${file} reads import.meta.env; use config.ts`);
    }
    if (/dangerouslySetInnerHTML/.test(code)) {
      found.push(`${file} uses dangerouslySetInnerHTML; render text instead`);
    }
  }
  return found;
}

const raw = import.meta.glob("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true });
// This file is left out: it quotes the forbidden patterns on purpose.
const realTree: Sources = Object.fromEntries(
  Object.entries(raw)
    .map(([path, text]): [string, string] => [path.replace(/^\.\//, ""), text as string])
    .filter(([path]) => path !== "architecture.test.ts"),
);

test("the real source tree follows the rules", () => {
  expect(Object.keys(realTree).length).toBeGreaterThan(5);
  expect(violations(realTree)).toEqual([]);
});

test("a feature importing another feature is reported", () => {
  const found = violations({
    "features/library/Bad.tsx": 'import { PdfViewer } from "../viewer/PdfViewer";',
  });
  expect(found).toHaveLength(1);
  expect(found[0]).toContain('imports feature "viewer"');
  expect(violations({ "features/library/Bad.ts": 'import("../../features/viewer")' })).toHaveLength(1);
});

test("a feature may import its own files and shared", () => {
  expect(
    violations({
      "features/library/A.tsx": 'import { b } from "./B"; import { c } from "../../shared/events";',
      "features/library/B.ts": "export const b = 1;",
    }),
  ).toEqual([]);
});

test("shared importing a feature is reported", () => {
  const found = violations({ "shared/events.tsx": 'import { x } from "../features/library";' });
  expect(found).toHaveLength(1);
  expect(found[0]).toContain("shared must not know features");
});

test("only App.tsx imports features, and only their index", () => {
  expect(violations({ "App.tsx": 'import { L } from "./features/library";' })).toEqual([]);
  expect(violations({ "App.tsx": 'import { L } from "./features/library/index";' })).toEqual([]);
  expect(violations({ "App.tsx": 'import { L } from "./features/library/LibraryPanel";' })).toHaveLength(1);
  expect(violations({ "main.tsx": 'import { L } from "./features/library";' })).toHaveLength(1);
});

test("fetch( is only allowed in shared/api.ts", () => {
  expect(violations({ "features/library/api.ts": "const r = await fetch(url);" })).toHaveLength(1);
  expect(violations({ "shared/api.ts": "const r = await fetch(url);" })).toEqual([]);
  expect(violations({ "shared/api.ts": "const r = await apiFetch(url);" })).toEqual([]);
  expect(violations({ "features/library/api.ts": "// fetch() is wrapped\nconst x = 1;" })).toEqual([]);
});

test("import.meta.env is only allowed in config.ts", () => {
  expect(violations({ "shared/api.ts": "const u = import.meta.env.VITE_X;" })).toHaveLength(1);
  expect(violations({ "config.ts": "const u = import.meta.env.VITE_X;" })).toEqual([]);
});

test("dangerouslySetInnerHTML is rejected", () => {
  const code = "<div dangerouslySetInnerHTML={{ __html: text }} />";
  expect(violations({ "features/assistant/AnswerView.tsx": code })).toHaveLength(1);
});
