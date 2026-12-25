import { copyFile, mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

import { build } from "esbuild";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const distDir = path.join(root, "dist");

const { values } = parseArgs({ options: { channel: { type: "string", default: "prod" } } });
if (values.channel !== "prod" && values.channel !== "dev") {
  throw new Error(`--channel must be prod or dev (got ${values.channel})`);
}

await mkdir(distDir, { recursive: true });

const shared = {
  bundle: true,
  define: { __HEXERA_DESKTOP_CHANNEL__: JSON.stringify(values.channel) },
  external: ["electron"],
  format: "cjs",
  platform: "node",
  sourcemap: true,
  target: "node22",
};

await Promise.all([
  build({
    ...shared,
    entryPoints: [path.join(root, "src/main.ts")],
    outfile: path.join(distDir, "main.cjs"),
  }),
  build({
    ...shared,
    entryPoints: [path.join(root, "src/preload.ts")],
    outfile: path.join(distDir, "preload.cjs"),
  }),
  copyFile(path.join(root, "src/offline.html"), path.join(distDir, "offline.html")),
]);
