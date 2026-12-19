import { BrowserWindow, Menu, shell, type MenuItemConstructorOptions } from "electron";

import { HEXERA_WEBSITE_URL } from "./config.ts";

export function installApplicationMenu({
  consoleUrl,
  createWindow,
}: {
  consoleUrl: URL;
  createWindow: () => BrowserWindow;
}): void {
  const isMac = process.platform === "darwin";

  const template: MenuItemConstructorOptions[] = [
    ...(isMac
      ? [
          {
            role: "appMenu" as const,
          },
        ]
      : []),
    {
      label: "File",
      submenu: [
        {
          label: "New Run",
          accelerator: "CmdOrCtrl+T",
          click: () => {
            const focused = BrowserWindow.getFocusedWindow();
            const targetUrl = new URL("/runs/new", consoleUrl.origin).toString();
            if (focused) {
              void focused.loadURL(targetUrl);
            } else {
              createWindow();
            }
          },
        },
        {
          label: "New Window",
          accelerator: "CmdOrCtrl+N",
          click: () => {
            createWindow();
          },
        },
        { type: "separator" },
        isMac ? { role: "close" } : { role: "quit" },
      ],
    },
    {
      role: "editMenu",
    },
    {
      label: "View",
      submenu: [
        {
          label: "Back",
          accelerator: "CmdOrCtrl+[",
          click: () => {
            const wc = BrowserWindow.getFocusedWindow()?.webContents;
            if (wc?.navigationHistory.canGoBack()) {
              wc.navigationHistory.goBack();
            }
          },
        },
        {
          label: "Forward",
          accelerator: "CmdOrCtrl+]",
          click: () => {
            const wc = BrowserWindow.getFocusedWindow()?.webContents;
            if (wc?.navigationHistory.canGoForward()) {
              wc.navigationHistory.goForward();
            }
          },
        },
        { type: "separator" },
        { role: "reload" },
        { role: "forceReload" },
        { type: "separator" },
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
        { type: "separator" },
        { role: "toggleDevTools" },
      ],
    },
    {
      role: "windowMenu",
    },
    {
      label: "Help",
      submenu: [
        {
          label: "Open Console in Browser",
          click: () => {
            void shell.openExternal(consoleUrl.toString());
          },
        },
        {
          label: "Hexera Website",
          click: () => {
            void shell.openExternal(HEXERA_WEBSITE_URL);
          },
        },
      ],
    },
  ];

  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}
