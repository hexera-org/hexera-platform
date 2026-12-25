import path from "node:path";
import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";

import { STATIC_SECURITY_HEADERS } from "./src/lib/security/csp";

const here = path.dirname(fileURLToPath(import.meta.url));

const nextConfig: NextConfig = {
  transpilePackages: ["@hexera/api-client"],
  // Pen test C-04: do not announce the framework on every response.
  poweredByHeader: false,
  // Pen test C-01/C-02/C-03: HSTS, nosniff, no framing, referrer and permissions policy on every response, static
  // files included. The page's full CSP is per request (it carries a nonce) and comes from src/proxy.ts.
  headers() {
    return Promise.resolve([{ headers: [...STATIC_SECURITY_HEADERS], source: "/:path*" }]);
  },
  // The console has two surfaces: /runs for the work and /settings/billing for the money. These
  // retired routes all showed a slice of one or the other; query strings ride along, so a saved
  // /usage?cursor= link still lands on the same ledger page. 307, not 308 - the map may move again.
  redirects() {
    return [
      { source: "/usage", destination: "/settings/billing", permanent: false },
      { source: "/conversations/:path*", destination: "/runs", permanent: false },
      { source: "/repair", destination: "/runs", permanent: false },
      // public/static/index.html is the API's own /ui shell (the local stack and the browser tests serve it from this
      // same tree); the console's own pages are the way in here, so it is never served as a page of its own
      { source: "/static/index.html", destination: "/runs", permanent: false },
    ];
  },
  // The container copies one self-contained tree rather than installing at image build time.
  output: "standalone",
  // In a pnpm workspace, tracing must start at the repository root: the console imports
  // @hexera/api-client from packages/, and a trace rooted at apps/console silently omits it -
  // which fails at runtime, not at build time.
  outputFileTracingRoot: path.join(here, "..", ".."),
};

export default nextConfig;
