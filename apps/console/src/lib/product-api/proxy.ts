import { createHmac } from "node:crypto";

type BuildProductApiRequestOptions = {
  baseUrl: string;
  ownerId: string | null;
  request: Request;
  routePath: string[];
  userTokenSecret?: string;
};

// AN ALLOWLIST, NOT A DENYLIST (pen test D-01, 24 Dec). Only these client headers reach the product API; everything
// else the browser sends is dropped. In particular a client's `authorization`, `x-admin-key`, `x-api-key` and the
// `x-user-*` identity headers are never relayed: the identity is the server-minted x-user-id/x-user-sig and the
// console's own MESH_API_KEY, set below after the copy. Cookies and hop-by-hop headers stay behind as before.
const FORWARDED_CLIENT_HEADERS = new Set([
  "accept",
  "accept-encoding",
  "accept-language",
  "cache-control",
  "content-type",
  "idempotency-key",
  "if-match",
  "if-modified-since",
  "if-none-match",
  "if-range",
  "if-unmodified-since",
  "range",
  "user-agent",
  "x-request-id",
]);

export async function buildProductApiRequest({
  baseUrl,
  ownerId,
  request,
  routePath,
  userTokenSecret,
}: BuildProductApiRequestOptions): Promise<Request> {
  if (!ownerId) {
    throw new Error("Authentication required");
  }

  const sourceUrl = new URL(request.url);
  const targetUrl = new URL(`/api/v1/${routePath.map(encodeURIComponent).join("/")}`, normalizedBaseUrl(baseUrl));
  targetUrl.search = sourceUrl.search;

  const headers = forwardedHeaders(request.headers);
  headers.set("x-user-id", ownerId);
  headers.set(LEAVE_PACKED, "1");

  if (userTokenSecret) {
    headers.set("x-user-sig", signOwnerId(ownerId, userTokenSecret));
  }

  if (process.env.MESH_API_KEY) {
    headers.set("x-api-key", process.env.MESH_API_KEY);
  }

  return new Request(targetUrl, {
    body: await requestBody(request),
    headers,
    method: request.method,
  });
}

export async function proxyProductApiRequest(
  request: Request,
  routePath: string[],
  ownerId: string | null,
): Promise<Response> {
  if (!ownerId) {
    return Response.json({ error: "Unauthorized" }, { status: 401 });
  }

  const baseUrl = process.env.HEXERA_API_BASE_URL;
  if (!baseUrl) {
    return Response.json(
      { error: "HEXERA_API_BASE_URL is not configured" },
      { status: 503 },
    );
  }

  const productRequest = await buildProductApiRequest({
    baseUrl,
    ownerId,
    request,
    routePath,
    userTokenSecret: process.env.USER_TOKEN_SECRET,
  });

  return relayedResponse(await fetch(productRequest));
}

// HEADERS THAT DESCRIBE THE UPSTREAM WIRE, NOT THE BODY WE FORWARD. Node's fetch decompresses a
// gzipped upstream body before handing it over, but leaves the upstream `content-encoding` and
// the compressed `content-length` on the Response. Returned as-is, that Response tells the browser
// "this body is gzip" about a body that is plain, and the browser refuses to read it: Firefox
// NS_ERROR_INVALID_CONTENT_ENCODING, Chrome ERR_CONTENT_DECODING_FAILED, both surfacing in the
// console as "Failed to fetch" / "Decoding failed". The product API gzips every reply over 8 KB, so
// every long intake turn failed and every short one passed. The relayed Response keeps the status
// and every other header, and lets the runtime describe the body it actually sends.
const UPSTREAM_WIRE_HEADERS = new Set(["content-encoding", "content-length", "transfer-encoding"]);

//
// A LONG BODY IS NOT UNPACKED ON THE WAY. The API is asked (LEAVE_PACKED) to name a gzipped body's packing in its own
// header (PACKED) rather than in `content-encoding`, so fetch hands the bytes over as they are and the browser unpacks
// them: a mesh of tens of megabytes is neither unpacked and packed again here nor sent in its long form. The API packs
// only for a browser that takes gzip (its `accept-encoding` is forwarded).
const LEAVE_PACKED = "x-relay-encoding";
const PACKED = "x-relay-encoded";

export function relayedResponse(upstream: Response): Response {
  const headers = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!UPSTREAM_WIRE_HEADERS.has(key.toLowerCase()) && key.toLowerCase() !== PACKED) {
      headers.set(key, value);
    }
  });
  const packed = upstream.headers.get(PACKED);
  if (packed) {
    headers.set("content-encoding", packed);
  }
  return new Response(upstream.body, {
    headers,
    status: upstream.status,
    statusText: upstream.statusText,
  });
}

function forwardedHeaders(source: Headers): Headers {
  const headers = new Headers();
  source.forEach((value, key) => {
    if (FORWARDED_CLIENT_HEADERS.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });
  return headers;
}

function normalizedBaseUrl(baseUrl: string): string {
  return baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/`;
}

function requestBody(request: Request): Promise<ArrayBuffer | null> {
  if (request.method === "GET" || request.method === "HEAD") {
    return Promise.resolve(null);
  }

  return request.arrayBuffer();
}

function signOwnerId(ownerId: string, secret: string): string {
  return createHmac("sha256", secret).update(ownerId).digest("hex");
}
