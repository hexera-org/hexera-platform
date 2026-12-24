import type { Metadata } from "next";

import { APPEARANCE_SCRIPT } from "@/app/_components/appearance-script";
import { FirebaseConfigScript } from "@/lib/firebase/config-script";
import { scriptNonce } from "@/lib/security/nonce";

import "./globals.css";

export const metadata: Metadata = {
  description: "Hexera public console",
  // THE TAB ICON. Without one the browser asks for /favicon.ico on the first page of every visit,
  // and the console has none: a 404 in the browser console on every first load. The brand mark the
  // sidebar and the sign-in header show is the icon, set in its black tile so it reads on any tab bar.
  icons: { icon: "/static/assets/icon.png" },
  title: "Hexera Console",
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // the CSP nonce src/proxy.ts minted for this request: our inline scripts carry it, Next stamps its own
  const nonce = await scriptNonce();
  return (
    /* the script below sets data-theme and data-viewport on <html> before React takes over: not a mismatch */
    <html lang="en" suppressHydrationWarning>
      {/* The saved Settings (Dark / Light, the colours) on <html> before the first paint, on EVERY page: a script a
          client-side navigation brings in never runs, so one in the dashboard alone left the page after a sign-in
          in the wrong colours until a reload. */}
      <head>
        <script dangerouslySetInnerHTML={{ __html: APPEARANCE_SCRIPT }} id="hexera-appearance" nonce={nonce} />
      </head>
      {/* Injected HERE rather than per page: `beforeInteractive` is only honoured from the root
          layout in the App Router, and every page that touches the Firebase SDK - the three auth
          pages and the console's own verification banner - needs the config before hydration. */}
      <FirebaseConfigScript nonce={nonce} />
      <body>{children}</body>
    </html>
  );
}
