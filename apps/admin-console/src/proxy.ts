// Responsibility: Mint a per-request script nonce and send the admin's full Content-Security-Policy with every page
//                 (pen test C-02). Report-Only for now: logged by the browser, nothing blocked. The enforced part and
//                 the other security headers are static and come from next.config.ts.
// Boundaries: headers only - IAP stays the gate (lib/auth/iap.ts); no auth decision is made here.
import { NextResponse, type NextRequest } from "next/server";

import { CSP_REPORT_ONLY, newNonce, pageCsp } from "@/lib/security/csp";

export function proxy(request: NextRequest) {
  const nonce = newNonce();
  const policy = pageCsp({ dev: process.env.NODE_ENV === "development", nonce });
  // Next reads the nonce out of the request's CSP header and stamps it on its own scripts
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set(CSP_REPORT_ONLY, policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set(CSP_REPORT_ONLY, policy);
  return response;
}

export const config = {
  matcher: [
    {
      missing: [
        { key: "next-router-prefetch", type: "header" },
        { key: "purpose", type: "header", value: "prefetch" },
      ],
      source: "/((?!api/|_next/static|_next/image|favicon.ico).*)",
    },
  ],
};
