/** 本机 Chrome 确定性取帧，按单场景顺序编码，防止并行渲染耗尽内存。 */
import { chromium } from "playwright-core";
import { build } from "esbuild";
import { mkdir, writeFile, rm } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
const sample = process.argv.includes("--proof");
const fps = 20;
const directory = ".frames";
const variants = [
  { width: 1080, height: 520, scale: 1.6, suffix: "" },
  { width: 360, height: 420, scale: 2, suffix: "-mobile" },
];
await mkdir(".evidence", { recursive: true });
await mkdir(directory, { recursive: true });
await build({
  entryPoints: ["scripts/record.tsx"],
  bundle: true,
  format: "iife",
  outdir: directory,
  minify: true,
});
const pagePath = resolve(directory, "index.html");
await writeFile(
  pagePath,
  `<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<base href="../public/"><link rel="stylesheet" href="../.frames/record.css"><style>body{margin:0}*{box-sizing:border-box}</style>
<body><script src="../.frames/record.js"></script></body></html>`,
);
const browser = await chromium.launch({ channel: "chrome" });
try {
  for (const { width, height, scale, suffix } of variants) {
    const page = await browser.newPage({
      viewport: { width, height },
      deviceScaleFactor: scale,
      colorScheme: "light",
    });
    page.on("pageerror", (error) => {
      throw error;
    });
    await page.goto(pathToFileURL(pagePath).href);
    const stories = await page.evaluate(() => window.stories);
    for (const { id, duration, starts } of stories) {
      const name = id + suffix;
      if (process.env.SCENE && process.env.SCENE !== name) continue;
      const count = duration * fps;
      const samples = starts
        .map((start) => Math.round((start + 1.7) * fps))
        .concat(count - 10);
      const files = [];
      for (let frame = 0; frame < count; frame++) {
        if (sample && !samples.includes(frame)) continue;
        const bounded = await page.evaluate(
          async ([id, time]) => {
            window.record(id, time);
            if (!document.images[0].complete) await document.images[0].decode();
            return (
              document.body.scrollHeight <= innerHeight + 1 &&
              document.body.scrollWidth <= innerWidth + 1 &&
              [
                ...document.querySelectorAll(
                  ".workspace,.detail,.frame,.collaboration",
                ),
              ].every(
                (el) =>
                  el.scrollHeight <= el.clientHeight + 1 &&
                  el.scrollWidth <= el.clientWidth + 1,
              )
            );
          },
          [id, frame / fps],
        );
        if (!bounded) throw new Error(`画面溢出 ${name} ${frame}`);
        const file = sample
          ? `.evidence/${name}-${frame}.png`
          : `${directory}/${name}-${frame}.png`;
        files.push(file);
        await page.screenshot({ path: file });
      }
      if (sample) continue;
      const output = `public/demos/${name}.webp`;
      execFileSync(
        "img2webp",
        [
          "-loop",
          "0",
          "-lossless",
          "-m",
          "2",
          "-d",
          String(1000 / fps),
          ...files,
          "-o",
          output,
        ],
        { stdio: "inherit", timeout: 240000 },
      );
      console.log(output, count, width * scale, height * scale);
      for (const file of files) await rm(file);
    }
    await page.close();
  }
} finally {
  await browser.close();
}
