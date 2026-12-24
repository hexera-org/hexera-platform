import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import test from "node:test";
import { gzipSync } from "node:zlib";

import { buildProductApiRequest, proxyProductApiRequest, relayedResponse } from "./proxy";

test("rejects unauthenticated requests before reaching the product API", async () => {
  await assert.rejects(
    () =>
      buildProductApiRequest({
        baseUrl: "https://api.hexera.ai",
        ownerId: null,
        request: new Request("https://console.hexera.ai/api/v1/client-config"),
        routePath: ["client-config"],
      }),
    /Authentication required/,
  );
});

test("builds product API requests with server-owned identity headers", async () => {
  const productRequest = await buildProductApiRequest({
    baseUrl: "https://api.hexera.ai/",
    ownerId: "user@example.com",
    request: new Request("https://console.hexera.ai/api/v1/chat/message?debug=1", {
      body: JSON.stringify({ content: "hello" }),
      headers: {
        "content-type": "application/json",
        cookie: "auth-cookie=private",
      },
      method: "POST",
    }),
    routePath: ["chat", "message"],
    userTokenSecret: "secret",
  });

  assert.equal(productRequest.url, "https://api.hexera.ai/api/v1/chat/message?debug=1");
  assert.equal(productRequest.method, "POST");
  assert.equal(productRequest.headers.get("x-user-id"), "user@example.com");
  assert.equal(productRequest.headers.get("x-user-sig")?.length, 64);
  assert.equal(productRequest.headers.get("cookie"), null);
  assert.equal(await productRequest.text(), JSON.stringify({ content: "hello" }));
});

test("forwards only allowlisted client headers; client credentials and identity never reach the API (D-01)", async () => {
  const saved = process.env.MESH_API_KEY;
  process.env.MESH_API_KEY = "server-key";
  try {
    const productRequest = await buildProductApiRequest({
      baseUrl: "https://api.hexera.ai",
      ownerId: "user@example.com",
      request: new Request("https://console.hexera.ai/api/v1/projects", {
        headers: {
          accept: "application/json",
          authorization: "Bearer client-forged",
          "content-type": "application/json",
          range: "bytes=0-99",
          "x-admin-key": "client-admin-key",
          "x-api-key": "client-api-key",
          "x-forwarded-for": "1.2.3.4",
          "x-user-id": "victim@example.com",
          "x-user-sig": "forged",
          "x-user-role": "admin",
          "x-anything-else": "1",
        },
      }),
      routePath: ["projects"],
      userTokenSecret: "secret",
    });
    const h = productRequest.headers;
    assert.equal(h.get("authorization"), null);
    assert.equal(h.get("x-admin-key"), null);
    assert.equal(h.get("x-user-role"), null);
    assert.equal(h.get("x-forwarded-for"), null);
    assert.equal(h.get("x-anything-else"), null);
    assert.equal(h.get("x-api-key"), "server-key");
    assert.equal(h.get("x-user-id"), "user@example.com");
    assert.notEqual(h.get("x-user-sig"), "forged");
    assert.equal(h.get("accept"), "application/json");
    assert.equal(h.get("content-type"), "application/json");
    assert.equal(h.get("range"), "bytes=0-99");
  } finally {
    if (saved === undefined) delete process.env.MESH_API_KEY;
    else process.env.MESH_API_KEY = saved;
  }
});

test("refuses unauthenticated proxy calls before checking deployment config", async () => {
  const response = await proxyProductApiRequest(
    new Request("https://console.hexera.ai/api/v1/client-config"),
    ["client-config"],
    null,
  );

  assert.equal(response.status, 401);
});

test("relays a gzipped upstream reply as the plain body fetch decoded it to", async () => {
  // The product API gzips every reply over 8 KB; fetch hands back the decoded body but keeps the
  // upstream wire headers. Forwarding them told the browser a plain body was gzip.
  const upstream = new Response(JSON.stringify({ reply: "x".repeat(9000) }), {
    headers: {
      "content-encoding": "gzip",
      "content-length": "1234",
      "content-type": "application/json",
      "x-request-id": "abc",
    },
    status: 200,
  });

  const relayed = relayedResponse(upstream);

  assert.equal(relayed.status, 200);
  assert.equal(relayed.headers.get("content-encoding"), null);
  assert.equal(relayed.headers.get("content-length"), null);
  assert.equal(relayed.headers.get("content-type"), "application/json");
  assert.equal(relayed.headers.get("x-request-id"), "abc");
  assert.equal((await relayed.json()).reply.length, 9000);
});

test("a body the API left packed reaches the browser packed, and named so", async () => {
  const packed = gzipSync(JSON.stringify({ surface: "x".repeat(9000) }));
  const relayed = relayedResponse(new Response(packed, {
    headers: { "content-type": "application/json", "x-relay-encoded": "gzip" },
  }));

  assert.equal(relayed.headers.get("content-encoding"), "gzip");
  assert.equal(relayed.headers.get("x-relay-encoded"), null);
  assert.deepEqual(Buffer.from(await relayed.arrayBuffer()), packed);
});

test("a long reply goes through in pieces, packed as the API sent it", async () => {
  // a real server and a real fetch: what the API's middleware (api/middleware/pieces.py) sends the relay
  const packed = gzipSync(randomBytes(40 * 1024 * 1024));
  const api = createServer((req, res) => {
    assert.equal(req.headers["x-relay-encoding"], "1");
    res.writeHead(200, { "content-type": "application/octet-stream", "x-relay-encoded": "gzip" });
    for (let at = 0; at < packed.length; at += 1 << 20) {
      res.write(packed.subarray(at, at + (1 << 20)));
    }
    res.end();
  }).listen(0);
  process.env.HEXERA_API_BASE_URL = `http://127.0.0.1:${(api.address() as AddressInfo).port}`;
  try {
    const relayed = await proxyProductApiRequest(
      new Request("https://console.hexera.ai/api/v1/simulation/j/section.bin", { headers: { "accept-encoding": "gzip" } }),
      ["simulation", "j", "section.bin"], "user@example.com",
    );
    assert.equal(relayed.headers.get("content-encoding"), "gzip");
    assert.equal(relayed.headers.get("content-length"), null);
    assert.ok(Buffer.from(await relayed.arrayBuffer()).equals(packed));
  } finally {
    delete process.env.HEXERA_API_BASE_URL;
    api.close();
  }
});

test("relays an upstream error status and body untouched", async () => {
  const upstream = new Response(JSON.stringify({ error: "nope" }), {
    headers: { "content-type": "application/json" },
    status: 422,
    statusText: "Unprocessable",
  });

  const relayed = relayedResponse(upstream);

  assert.equal(relayed.status, 422);
  assert.equal(relayed.statusText, "Unprocessable");
  assert.deepEqual(await relayed.json(), { error: "nope" });
});
