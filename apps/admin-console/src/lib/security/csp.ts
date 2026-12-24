// Responsibility: The admin console's browser security headers (pen test C-01..C-04, 24 Dec): the static set every
//                 response carries, and the Content-Security-Policy src/proxy.ts mints per request.
// Boundaries: pure - no request, no DOM; next.config.ts and src/proxy.ts are the only callers.

export const CSP_ENFORCED = "Content-Security-Policy";
export const CSP_REPORT_ONLY = "Content-Security-Policy-Report-Only";

/** Safe to enforce on every response today: nothing may frame the admin, no plugins, no <base> rewriting. */
export const ENFORCED_CSP = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'";

export const STATIC_SECURITY_HEADERS: ReadonlyArray<{ key: string; value: string }> = [
  { key: CSP_ENFORCED, value: ENFORCED_CSP },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), hid=(), "
      + "midi=(), magnetometer=(), gyroscope=(), accelerometer=(), browsing-topics=()",
  },
];

/** The full page policy. The admin's browser talks only to itself (server actions and its own API routes; the
 *  Google, Stripe and outreach APIs are called from the server), so everything is 'self'. Shipped Report-Only
 *  (see src/proxy.ts) until the pages have been walked under it. */
export function pageCsp({ nonce, dev = false }: { nonce: string; dev?: boolean }): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}'${dev ? " 'unsafe-eval'" : ""}`,
    // recharts and the pages set inline style attributes; styles cannot run script
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
  ].join("; ");
}

export function newNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}
