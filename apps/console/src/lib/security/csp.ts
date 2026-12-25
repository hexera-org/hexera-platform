// Responsibility: The console's browser security headers (pen test C-01..C-04, 24 Dec): the static set every
//                 response carries, and the Content-Security-Policy the proxy (src/proxy.ts) mints per request.
// Owns: which origins the console's pages may load scripts, frames and connections from.
// Boundaries: pure - no request, no DOM; next.config.ts and src/proxy.ts are the only callers.

/** The header names a policy ships under. Report-Only first: it is logged by the browser, never enforced. */
export const CSP_ENFORCED = "Content-Security-Policy";
export const CSP_REPORT_ONLY = "Content-Security-Policy-Report-Only";

/** The part of the policy that can be enforced today with no risk to any page: nothing may frame the console (the
 *  clickjacking finding), no plugin content, no <base> rewriting relative URLs. None of these depends on what a page
 *  loads, so they ship enforced from next.config.ts on every response, static files included. */
export const ENFORCED_CSP = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'";

/** Every response, static files included (next.config.ts headers()). */
export const STATIC_SECURITY_HEADERS: ReadonlyArray<{ key: string; value: string }> = [
  { key: CSP_ENFORCED, value: ENFORCED_CSP },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
  // Only features the console never uses. Fullscreen and clipboard are left alone: the viewer and the API-key page
  // use them.
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), hid=(), "
      + "midi=(), magnetometer=(), gyroscope=(), accelerometer=(), browsing-topics=()",
  },
];

/** An origin ("https://host[:port]") out of a URL, or null for anything that is not an http(s) URL. */
export function originOf(url: string | undefined | null): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.origin : null;
  } catch {
    return null;
  }
}

/** The WebSocket origin that goes with an http(s) origin (the run's live events come over wss:// from the API). */
function wsOriginOf(origin: string): string {
  return origin.replace(/^http/, "ws");
}

// Firebase Auth (Identity Platform) and its reCAPTCHA Enterprise bot check, the only third parties a console page
// talks to from the browser (lib/firebase/client.ts).
const GOOGLE_SCRIPT = ["https://apis.google.com", "https://www.google.com/recaptcha/", "https://www.gstatic.com/recaptcha/"];
const GOOGLE_CONNECT = [
  "https://identitytoolkit.googleapis.com",
  "https://securetoken.googleapis.com",
  "https://www.googleapis.com",
  "https://recaptchaenterprise.googleapis.com",
  "https://www.google.com/recaptcha/",
];
const GOOGLE_FRAME = ["https://www.google.com/recaptcha/", "https://recaptcha.google.com/recaptcha/"];

export type CspInput = {
  /** This request's script nonce: Next stamps it on its own inline scripts, the layout on ours. */
  nonce: string;
  /** NEXT_PUBLIC_HEXERA_API_BASE_URL: the page's WebSocket (and any direct call) goes to the product API. */
  apiBaseUrl?: string | null;
  /** NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN: the Firebase auth helper iframe. */
  firebaseAuthDomain?: string | null;
  /** `next dev` needs eval for its fast refresh. */
  dev?: boolean;
};

/** The full policy for a page. Shipped Report-Only (see src/proxy.ts): it is strict - no 'unsafe-inline' for
 *  scripts, so an injected inline handler like the C-07 payload is refused - and the console's pages have not been
 *  walked under it yet. */
export function pageCsp({ nonce, apiBaseUrl, firebaseAuthDomain, dev = false }: CspInput): string {
  const api = originOf(apiBaseUrl);
  const authOrigin = firebaseAuthDomain ? originOf(`https://${firebaseAuthDomain.replace(/^https?:\/\//, "")}`) : null;
  const connect = ["'self'", ...(api ? [api, wsOriginOf(api)] : []), ...GOOGLE_CONNECT];
  const directives: Array<[string, string[]]> = [
    ["default-src", ["'self'"]],
    ["script-src", ["'self'", `'nonce-${nonce}'`, ...GOOGLE_SCRIPT, ...(dev ? ["'unsafe-eval'"] : [])]],
    // the page modules draw with inline style attributes throughout (public/static/js); styles cannot run script
    ["style-src", ["'self'", "'unsafe-inline'"]],
    ["img-src", ["'self'", "data:", "blob:", ...(api ? [api] : [])]],
    ["font-src", ["'self'", "data:"]],
    ["connect-src", connect],
    ["worker-src", ["'self'", "blob:"]],
    ["frame-src", ["'self'", ...GOOGLE_FRAME, ...(authOrigin ? [authOrigin] : [])]],
    ["form-action", ["'self'"]],
    ["frame-ancestors", ["'none'"]],
    ["object-src", ["'none'"]],
    ["base-uri", ["'self'"]],
  ];
  return directives.map(([name, values]) => `${name} ${values.join(" ")}`).join("; ");
}

/** A fresh base64 nonce: 128 random bits, per request. */
export function newNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}
