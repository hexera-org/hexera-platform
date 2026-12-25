// Replaced at build time by scripts/build.mjs; absent when the sources run unbundled (tests).
declare const __HEXERA_DESKTOP_CHANNEL__: string | undefined;

export type DesktopChannel = "prod" | "dev";

export type ChannelConfig = {
  appName: string;
  appUserModelId: string;
  consoleUrl: string;
  protocolScheme: string;
};

// The dev app is a separate application, so it installs and runs beside prod. Keep the names, ids
// and schemes in step with electron-builder.yml (prod) and electron-builder.dev.yml (dev).
export const CHANNELS: Record<DesktopChannel, ChannelConfig> = {
  prod: {
    appName: "Hexera",
    appUserModelId: "ai.hexera.desktop",
    consoleUrl: "https://console.hexera.ai",
    protocolScheme: "hexera",
  },
  dev: {
    appName: "Hexera Dev",
    appUserModelId: "ai.hexera.desktop.dev",
    consoleUrl: "https://dev.console.hexera.ai",
    protocolScheme: "hexera-dev",
  },
};

export const CHANNEL: DesktopChannel =
  typeof __HEXERA_DESKTOP_CHANNEL__ === "string" && __HEXERA_DESKTOP_CHANNEL__ === "dev"
    ? "dev"
    : "prod";

export const APP_NAME = CHANNELS[CHANNEL].appName;
export const APP_USER_MODEL_ID = CHANNELS[CHANNEL].appUserModelId;
export const DEFAULT_CONSOLE_URL = CHANNELS[CHANNEL].consoleUrl;
export const PROTOCOL_SCHEME = CHANNELS[CHANNEL].protocolScheme;
export const HEXERA_WEBSITE_URL = "https://hexera.ai";
export const SESSION_PARTITION = "persist:hexera";
export const WINDOW_BACKGROUND_COLOR = "#050505";

const AUTH_HOST_SUFFIXES = [".firebaseapp.com", ".web.app"];
const AUTH_EXACT_HOSTS = new Set(["accounts.google.com", "identitytoolkit.googleapis.com"]);
const DOWNLOAD_EXACT_HOSTS = new Set(["storage.googleapis.com"]);
const DOWNLOAD_HOST_SUFFIXES = [".storage.googleapis.com"];

export function resolveConsoleUrl(
  env: NodeJS.ProcessEnv = process.env,
  defaultUrl: string = DEFAULT_CONSOLE_URL,
): URL {
  const raw = env.HEXERA_DESKTOP_URL?.trim();
  if (!raw) {
    return new URL(defaultUrl);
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

export function resolveDeepLink(
  rawUrl: string,
  consoleUrl: URL,
  scheme: string = PROTOCOL_SCHEME,
): string | null {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return null;
  }
  if (parsed.protocol !== `${scheme}:`) {
    return null;
  }
  const segments = [parsed.hostname, parsed.pathname.replace(/^\/+/, "")].filter(Boolean);
  const path = segments.length > 0 ? `/${segments.join("/")}` : "/";
  const target = new URL(path, consoleUrl.origin);
  target.search = parsed.search;
  target.hash = parsed.hash;
  return target.toString();
}
