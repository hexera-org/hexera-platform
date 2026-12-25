export const DEFAULT_CONSOLE_URL = "https://console.hexera.ai";
export const HEXERA_WEBSITE_URL = "https://hexera.ai";
export const APP_USER_MODEL_ID = "ai.hexera.desktop";
export const SESSION_PARTITION = "persist:hexera";
export const WINDOW_BACKGROUND_COLOR = "#050505";

const AUTH_HOST_SUFFIXES = [".firebaseapp.com", ".web.app"];
const AUTH_EXACT_HOSTS = new Set(["accounts.google.com", "identitytoolkit.googleapis.com"]);
const DOWNLOAD_EXACT_HOSTS = new Set(["storage.googleapis.com"]);
const DOWNLOAD_HOST_SUFFIXES = [".storage.googleapis.com"];

export function resolveConsoleUrl(env: NodeJS.ProcessEnv = process.env): URL {
  const raw = env.HEXERA_DESKTOP_URL?.trim();
  if (!raw) {
    return new URL(DEFAULT_CONSOLE_URL);
  }
  const parsed = new URL(raw);
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    throw new Error(`HEXERA_DESKTOP_URL must use http or https (got ${parsed.protocol})`);
  }
  return parsed;
}

export function isInAppNavigation(candidate: string, appOrigin: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return false;
  }

  if (parsed.protocol === "blob:" || parsed.protocol === "data:" || parsed.protocol === "about:") {
    return true;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return false;
  }
  if (parsed.origin === appOrigin) {
    return true;
  }
  const host = parsed.hostname.toLowerCase();
  if (AUTH_EXACT_HOSTS.has(host)) {
    return true;
  }
  return AUTH_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix));
}

export function isArtifactDownloadUrl(candidate: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") {
    return false;
  }
  const host = parsed.hostname.toLowerCase();
  if (DOWNLOAD_EXACT_HOSTS.has(host)) {
    return true;
  }
  return DOWNLOAD_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix));
}

export function isSafeExternalUrl(candidate: string): boolean {
  try {
    const parsed = new URL(candidate);
    return parsed.protocol === "https:" || parsed.protocol === "http:" || parsed.protocol === "mailto:";
  } catch {
    return false;
  }
}

export function isSameOriginUrl(candidate: string, origin: URL): boolean {
  try {
    return new URL(candidate).origin === origin.origin;
  } catch {
    return false;
  }
}

// A hexera:// link only ever selects a path (plus query and fragment) on the console origin.
// The hexera: scheme keeps backslashes literally, and `/\host` or `//host` resolved against an
// https base would switch hosts, so anything that could leave the console origin is rejected.
export function resolveDeepLink(rawUrl: string, consoleUrl: URL): string | null {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return null;
  }
  if (parsed.protocol !== "hexera:") {
    return null;
  }
  const rawPath = [parsed.hostname, parsed.pathname.replace(/^\/+/, "")].filter(Boolean).join("/");
  let decodedPath: string;
  try {
    decodedPath = decodeURIComponent(rawPath);
  } catch {
    return null;
  }
  // eslint-disable-next-line no-control-regex
  if (/[\\\u0000-\u001f\u007f]/.test(decodedPath) || decodedPath.startsWith("/")) {
    return null;
  }
  const target = new URL(consoleUrl.origin);
  target.pathname = `/${rawPath}`;
  target.search = parsed.search;
  target.hash = parsed.hash;
  if (target.origin !== consoleUrl.origin) {
    return null;
  }
  return target.toString();
}
