/**
 * The address of the person at the browser, as the console's own front end saw it.
 *
 * Sign-in reaches the product API from this server, so the API sees the console's address for
 * everybody. The console forwards the real one so the API can limit sign-in attempts per person
 * rather than per console (the API believes it only alongside the service key).
 *
 * WHICH X-Forwarded-For ENTRY. Google's front ends APPEND to the header; anything to the left of
 * what they appended was written by the client and is never used. Through the load balancer in
 * front of the console the chain ends "<client>, <load balancer>", so the caller is the SECOND
 * entry from the right. Reached directly on its run.app address, Cloud Run appends only
 * "<client>", so the caller is the LAST entry. The Host tells the two apart: the run.app front end
 * routes by Host, so a request carrying a run.app Host arrived that way.
 */
const LOAD_BALANCER_HOPS = 2;
const DIRECT_HOPS = 1;

export function endUserAddress(request: Request | undefined | null): string | null {
  if (!request) return null;
  const header = request.headers.get("x-forwarded-for");
  if (!header) return null;
  const chain = header
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  const host = (request.headers.get("host") ?? hostOf(request.url)).toLowerCase().split(":")[0];
  const hops = host.endsWith(".run.app") ? DIRECT_HOPS : LOAD_BALANCER_HOPS;
  if (chain.length < hops) return null;
  const address = chain[chain.length - hops];
  return isAddress(address) ? address : null;
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return "";
  }
}

//: an IPv4 or IPv6 literal, nothing else: the value travels as a header and becomes a bucket name
function isAddress(value: string): boolean {
  return /^[0-9a-fA-F:.]{2,45}$/.test(value) && (value.includes(".") || value.includes(":"));
}
