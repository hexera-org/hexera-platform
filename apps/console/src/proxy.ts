// Responsibility: Mint a per-request script nonce and send the console's full Content-Security-Policy with every
//                 page (pen test C-02). Report-Only for now: the browser logs what the strict policy would refuse,
//                 nothing is blocked. The enforced part (frame-ancestors, object-src, base-uri) and the other security
//                 headers are static and come from next.config.ts.
// Boundaries: headers only - no auth, no redirects.
import { NextResponse, type NextRequest } from "next/server";

import { CSP_REPORT_ONLY, newNonce, pageCsp } from "@/lib/security/csp";

// READ AT RUNTIME, by a computed key: a literal process.env.NEXT_PUBLIC_* is inlined at build time, and the console
// image is built in CI without these values (see lib/firebase/config-script.tsx).
const env = (name: string): string | undefined => process.env[name];

export function proxy(request: NextRequest) {
  const nonce = newNonce();
  const policy = pageCsp({
    apiBaseUrl: env("NEXT_PUBLIC_HEXERA_API_BASE_URL"),
    dev: process.env.NODE_ENV === "development",
    firebaseAuthDomain: env("NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN"),
    nonce,
  });
  // Next reads the nonce out of the request's CSP header and stamps it on its own scripts; x-nonce is for ours.
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set(CSP_REPORT_ONLY, policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set(CSP_REPORT_ONLY, policy);
  return response;
}

export const config = {
  // pages only: not the API routes, Next's static chunks and image optimiser, or the public static tree
  matcher: [
    {
      missing: [
        { key: "next-router-prefetch", type: "header" },
        { key: "purpose", type: "header", value: "prefetch" },
      ],
      source: "/((?!api/|_next/static|_next/image|static/|favicon.ico|readyz).*)",
    },
  ],
};
