import path from "node:path";
import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";

import { STATIC_SECURITY_HEADERS } from "./src/lib/security/csp";

const here = path.dirname(fileURLToPath(import.meta.url));

const nextConfig: NextConfig = {
  transpilePackages: ["@hexera/api-client"],
  // Pen test C-04: do not announce the framework on every response.
  poweredByHeader: false,
  // Pen test C-01/C-02/C-03: HSTS, nosniff, no framing, referrer and permissions policy on every response. The
  // page's full CSP is per request (it carries a nonce) and comes from src/proxy.ts.
  headers() {
    return Promise.resolve([{ headers: [...STATIC_SECURITY_HEADERS], source: "/:path*" }]);
  },
  // The container copies one self-contained tree rather than installing at image build time.
  output: "standalone",
  // In a pnpm workspace, tracing must start at the repository root: this app imports
  // @hexera/api-client from packages/, and a trace rooted here silently omits it - which fails at
  // runtime, not at build time.
  outputFileTracingRoot: path.join(here, "..", ".."),
};

export default nextConfig;
