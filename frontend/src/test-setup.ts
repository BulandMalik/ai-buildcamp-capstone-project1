// Vitest setup (see vite.config.ts): tells React it runs under tests, so state updates
// inside act() do not warn, and unmounts what each test rendered.
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
afterEach(cleanup);
