/** 独立官网只输出同目录资源。经典脚本允许 Chrome 在 file 协议下直接打开。 */
import { cp, mkdir, copyFile } from "node:fs/promises";
import { build } from "esbuild";
await mkdir("dist", { recursive: true });
await cp("public", "dist", { recursive: true });
await copyFile("index.html", "dist/index.html");
await build({
  entryPoints: { app: "src/main.tsx" },
  outdir: "dist",
  bundle: true,
  format: "iife",
  minify: true,
  logLevel: "info",
  target: "es2022",
});
