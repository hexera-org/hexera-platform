// Responsibility: This request's CSP script nonce (minted by src/proxy.ts) for the console's own inline scripts.
// Boundaries: server components only.
import { headers } from "next/headers";

export async function scriptNonce(): Promise<string | undefined> {
  return (await headers()).get("x-nonce") ?? undefined;
}
