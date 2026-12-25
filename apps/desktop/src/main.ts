import path from "node:path";

import { app, BrowserWindow, Notification, screen, session, shell } from "electron";

import {
  APP_USER_MODEL_ID,
  SESSION_PARTITION,
  WINDOW_BACKGROUND_COLOR,
  isArtifactDownloadUrl,
  isInAppNavigation,
  isSafeExternalUrl,
  isSameOriginUrl,
  resolveConsoleUrl,
  resolveDeepLink,
} from "./config.ts";
import { installApplicationMenu } from "./menu.ts";
import {
  desktopCssForPlatform,
  detectCompletedTransitions,
  formatRunTitle,
  type OpsRun,
} from "./ops.ts";
import {
  MIN_WINDOW_HEIGHT,
  MIN_WINDOW_WIDTH,
  defaultZoomFactorForDisplay,
  loadWindowState,
  saveWindowState,
} from "./window-state.ts";

const OPS_POLL_MS = 20_000;
const consoleUrl = resolveConsoleUrl();
const desktopCss = desktopCssForPlatform(process.platform);
const stateFilePath = () => path.join(app.getPath("userData"), "window-state.json");

let primaryWindow: BrowserWindow | null = null;
let pendingDeepLink: string | null = null;
let previousRuns: OpsRun[] = [];
let pollTimer: NodeJS.Timeout | null = null;

function openExternalSafely(url: string): void {
  if (isSafeExternalUrl(url)) {
    void shell.openExternal(url);
  }
}

async function pollRunNotifications(): Promise<void> {
  if (!Notification.isSupported()) {
    return;
  }
  const appSession = session.fromPartition(SESSION_PARTITION);
  try {
    const res = await appSession.fetch(`${consoleUrl.origin}/api/v1/simulation?limit=20`, {
      cache: "no-store",
    });
    if (!res.ok) {
      return;
    }
    const contentType = res.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) {
      return;
    }
    const body = (await res.json()) as { items?: OpsRun[] };
    const nextRuns = Array.isArray(body.items) ? body.items : [];
    const transitions = detectCompletedTransitions(previousRuns, nextRuns);
    previousRuns = nextRuns;

    for (const { run, outcome } of transitions) {
      const note = new Notification({
        title: outcome === "succeeded" ? "Hexera run completed" : "Hexera run failed",
        body: formatRunTitle(run),
      });
      note.on("click", () => {
        const targetUrl = new URL(`/runs/${encodeURIComponent(run.id)}`, consoleUrl.origin).toString();
        if (primaryWindow && !primaryWindow.isDestroyed()) {
          if (primaryWindow.isMinimized()) {
            primaryWindow.restore();
          }
          primaryWindow.focus();
          void primaryWindow.loadURL(targetUrl);
        } else {
          createWindow(targetUrl);
        }
      });
      note.show();
    }
  } catch {
    // Ignore transient network errors while polling notifications.
  }
}

function createWindow(initialUrl: string = consoleUrl.toString()): BrowserWindow {
  const saved = loadWindowState(stateFilePath());
  const isMac = process.platform === "darwin";
  const isWin = process.platform === "win32";

  const win = new BrowserWindow({
    width: saved.width,
    height: saved.height,
    x: saved.x,
    y: saved.y,
    minWidth: MIN_WINDOW_WIDTH,
    minHeight: MIN_WINDOW_HEIGHT,
    show: false,
    title: "Hexera",
    backgroundColor: WINDOW_BACKGROUND_COLOR,
    ...(isMac
      ? {
          titleBarStyle: "hiddenInset" as const,
          trafficLightPosition: { x: 16, y: 14 },
        }
      : isWin
        ? {
            titleBarStyle: "hidden" as const,
            titleBarOverlay: {
              color: WINDOW_BACKGROUND_COLOR,
              symbolColor: "#e2e0d4",
              height: 36,
            },
          }
        : {}),
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      partition: SESSION_PARTITION,
      preload: path.join(__dirname, "preload.cjs"),
      sandbox: true,
      spellcheck: true,
    },
  });

  if (saved.isMaximized) {
    win.maximize();
  }

  win.once("ready-to-show", () => {
    win.show();
  });

  win.on("page-title-updated", (event) => {
    event.preventDefault();
  });

  const display = screen.getDisplayMatching(win.getBounds());
  const initialZoom = saved.zoomFactor ?? defaultZoomFactorForDisplay(display.workAreaSize.width);
  let zoomApplied = false;

  const persistBounds = () => {
    if (win.isDestroyed()) {
      return;
    }
    const bounds = win.getNormalBounds();
    saveWindowState(stateFilePath(), {
      width: bounds.width,
      height: bounds.height,
      x: bounds.x,
      y: bounds.y,
      isMaximized: win.isMaximized(),
      zoomFactor: win.webContents.isDestroyed() ? initialZoom : win.webContents.getZoomFactor(),
    });
  };

  win.on("close", persistBounds);
  win.on("closed", () => {
    if (primaryWindow === win) {
      primaryWindow = null;
    }
  });

  const injectDesktopPolish = () => {
    if (win.isDestroyed() || win.webContents.isDestroyed()) {
      return;
    }
    const current = win.webContents.getURL();
    if (current.startsWith(consoleUrl.origin)) {
      void win.webContents.insertCSS(desktopCss).catch(() => {});
    }
  };

  win.webContents.on("dom-ready", () => {
    if (!zoomApplied) {
      zoomApplied = true;
      win.webContents.setZoomFactor(initialZoom);
    }
    injectDesktopPolish();
  });
  win.webContents.on("did-navigate", injectDesktopPolish);
  win.webContents.on("did-navigate-in-page", injectDesktopPolish);

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isArtifactDownloadUrl(url)) {
      win.webContents.downloadURL(url);
      return { action: "deny" };
    }
    if (isInAppNavigation(url, consoleUrl.origin)) {
      return { action: "allow" };
    }
    openExternalSafely(url);
    return { action: "deny" };
  });

  win.webContents.on("will-navigate", (event, url) => {
    if (isArtifactDownloadUrl(url)) {
      event.preventDefault();
      win.webContents.downloadURL(url);
      return;
    }
    if (!isInAppNavigation(url, consoleUrl.origin)) {
      event.preventDefault();
      openExternalSafely(url);
    }
  });

  win.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      if (!isMainFrame || errorCode === -3 || validatedURL.startsWith("file://")) {
        return;
      }
      void win.loadFile(path.join(__dirname, "offline.html"), {
        query: {
          target: validatedURL || consoleUrl.toString(),
          reason: errorDescription || `ERR_${errorCode}`,
        },
      });
    },
  );

  void win.loadURL(initialUrl);

  if (!primaryWindow) {
    primaryWindow = win;
  }
  return win;
}

// loadURL does not raise will-navigate, so a deep-link target is checked against the console
// origin here as well as in resolveDeepLink before it is ever loaded.
function resolveDeepLinkTarget(rawUrl: string): string | null {
  const target = resolveDeepLink(rawUrl, consoleUrl);
  return target && isSameOriginUrl(target, consoleUrl) ? target : null;
}

function handleDeepLink(rawUrl: string): void {
  const target = resolveDeepLinkTarget(rawUrl);
  if (!target) {
    return;
  }
  if (!app.isReady()) {
    pendingDeepLink = target;
    return;
  }
  if (primaryWindow && !primaryWindow.isDestroyed()) {
    if (primaryWindow.isMinimized()) {
      primaryWindow.restore();
    }
    primaryWindow.focus();
    void primaryWindow.loadURL(target);
  } else {
    createWindow(target);
  }
}

if (process.platform === "win32") {
  app.setAppUserModelId(APP_USER_MODEL_ID);
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.setAsDefaultProtocolClient("hexera");

  app.on("open-url", (event, url) => {
    event.preventDefault();
    if (!url.startsWith("hexera://")) {
      return;
    }
    handleDeepLink(url);
  });

  app.on("second-instance", (_event, argv) => {
    const deepLinkArg = argv.find((arg) => arg.startsWith("hexera://"));
    if (deepLinkArg) {
      handleDeepLink(deepLinkArg);
      return;
    }
    if (primaryWindow && !primaryWindow.isDestroyed()) {
      if (primaryWindow.isMinimized()) {
        primaryWindow.restore();
      }
      primaryWindow.focus();
    }
  });

  app.whenReady().then(() => {
    const appSession = session.fromPartition(SESSION_PARTITION);
    appSession.setPermissionRequestHandler((_webContents, permission, callback) => {
      const allowed = permission === "clipboard-read" || permission === "clipboard-sanitized-write";
      callback(allowed);
    });

    appSession.on("will-download", (_event, item) => {
      item.once("done", (_doneEvent, state) => {
        if (state === "completed" && Notification.isSupported()) {
          const savePath = item.getSavePath();
          const note = new Notification({
            title: "Download complete",
            body: item.getFilename(),
          });
          note.on("click", () => {
            if (savePath) {
              shell.showItemInFolder(savePath);
            }
          });
          note.show();
        }
      });
    });

    installApplicationMenu({ consoleUrl, createWindow: () => createWindow() });

    const argvDeepLink = process.argv.find((arg) => arg.startsWith("hexera://"));
    const resolvedStartup =
      pendingDeepLink ??
      (argvDeepLink ? resolveDeepLinkTarget(argvDeepLink) : null) ??
      consoleUrl.toString();

    createWindow(resolvedStartup);

    void pollRunNotifications();
    pollTimer = setInterval(() => {
      void pollRunNotifications();
    }, OPS_POLL_MS);

    app.on("activate", () => {
      if (BrowserWindow.getAllWindows().length === 0) {
        createWindow();
      }
    });
  });

  app.on("before-quit", () => {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      app.quit();
    }
  });
}
