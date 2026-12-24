/** 仅打包登记的公开资源。清理旧产物后再复制，避免下线素材留在发布目录。 */
import { rm, mkdir, copyFile, readFile, realpath } from "node:fs/promises";
import { resolve, join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
process.chdir(fileURLToPath(new URL("../", import.meta.url)));
await rm("dist", { recursive: true, force: true });
await mkdir("dist");
await copyFile("index.html", "dist/index.html");
for (const file of ["favicon.ico", "mark.svg"])
  await copyFile("public/" + file, "dist/" + file);
const catalog = JSON.parse(
  await readFile("src/features/demos/catalog.json", "utf8"),
);
const demosRoot = resolve("public/demos");
if ((await realpath(demosRoot)) !== demosRoot)
  throw new Error("素材目录不能为符号链接");
await mkdir("dist/demos");
for (const scene of catalog.scenes) {
  for (const device of ["desktop", "mobile"]) {
    for (const theme of ["light", "dark"]) {
      const clip = scene.recordings[device][theme];
      const name = [scene.id, device, theme].join("-");
      if (
        !/^[a-z]+$/.test(scene.id) ||
        clip.poster !== name + ".webp" ||
        clip.animation !== name + "-loop.webp"
      )
        throw new Error("实录文件与场景、端型或主题不符");
      for (const file of [clip.poster, clip.animation]) {
        const path = resolve("public/demos", file);
        if ((await realpath(path)) !== join(demosRoot, file))
          throw new Error("不能发布符号链接");
        await copyFile(path, "dist/demos/" + file);
      }
    }
  }
}
await build({
  entryPoints: { app: "src/main.tsx" },
  outdir: "dist",
  bundle: true,
  format: "iife",
  minify: true,
  logLevel: "info",
  target: "es2022",
});
