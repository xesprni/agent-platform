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
const demosRoot = await realpath("public/demos");
for (const scene of catalog.scenes) {
  for (const variants of Object.values(scene.recordings)) {
    for (const clip of Object.values(variants)) {
      await mkdir("dist/demos", { recursive: true });
      for (const file of [
        clip.src,
        clip.poster,
        ...(clip.animation ? [clip.animation] : []),
      ]) {
        if (
          typeof file !== "string" ||
          !/^[-_a-zA-Z0-9]+\.(mp4|webm|png|jpg|jpeg|gif|webp)$/.test(file)
        )
          throw new Error("录屏文件名无效");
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
