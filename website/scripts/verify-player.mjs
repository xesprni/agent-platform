/** 仅在测试页拦截同源请求并注入纯色媒体，验证播放器状态。测试文件不写入源清单、构建或证据目录。 */
import assert from "node:assert/strict";
import { rangeOf } from "./preview.mjs";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { promisify } from "node:util";
import { build } from "esbuild";
const run = promisify(execFile);

async function samples() {
  const temp = await mkdtemp("node_modules/.media-test-");
  try {
    const files = {};
    for (const [ext, codec] of [
      ["mp4", ["-c:v", "libx264", "-movflags", "+faststart"]],
      ["webm", ["-c:v", "libvpx-vp9"]],
      ["jpg", ["-frames:v", "1"]],
      ["gif", ["-vf", "fade=in:0:4", "-frames:v", "5"]],
    ]) {
      const path = join(temp, "solid." + ext);
      await run(
        "ffmpeg",
        [
          "-v",
          "error",
          "-nostdin",
          "-f",
          "lavfi",
          "-i",
          "color=c=navy:s=320x180:r=10:d=8",
          "-an",
          ...codec,
          path,
        ],
        { timeout: 30000 },
      );
      files[ext] = await readFile(path);
    }
    return files;
  } finally {
    await rm(temp, { force: true, recursive: true });
  }
}
function clip(name, ext = "mp4") {
  return {
    src: name + "." + ext,
    poster: name + ".jpg",
    width: 320,
    height: 180,
    starts: [0, 2, 4, 6],
    animation: name + ".gif",
  };
}
async function testBundle() {
  const catalog = JSON.parse(
    await readFile("src/features/demos/catalog.json", "utf8"),
  );
  for (const scene of catalog.scenes) scene.recordings = {};
  catalog.scenes[0].recordings = {
    desktop: { light: clip("day"), dark: clip("night", "webm") },
    mobile: { dark: clip("phone") },
  };
  catalog.scenes[1].recordings = { mobile: { dark: clip("retry") } };
  const result = await build({
    entryPoints: ["src/main.tsx"],
    bundle: true,
    format: "iife",
    write: false,
    outdir: "dist",
    minify: true,
    target: "es2022",
    plugins: [
      {
        name: "isolated-media",
        setup(builder) {
          builder.onLoad({ filter: /catalog\.json$/ }, () => ({
            contents: JSON.stringify(catalog),
            loader: "json",
          }));
        },
      },
    ],
  });
  return {
    script: result.outputFiles.find((file) => file.path.endsWith(".js"))
      .contents,
    steps: catalog.scenes[0].steps,
  };
}
async function watchRequests(page, url) {
  const { script, steps } = await testBundle();
  const files = await samples();
  const requested = new Set();
  const errors = [];
  let corrupt = true;
  const types = {
    mp4: "video/mp4",
    webm: "video/webm",
    jpg: "image/jpeg",
    gif: "image/gif",
  };
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/*", (route) => {
    const target = new URL(route.request().url());
    if (target.origin !== new URL(url).origin) {
      errors.push(target.href);
      return route.abort();
    }
    if (target.href === url + "app.js")
      return route.fulfill({
        contentType: "text/javascript",
        body: Buffer.from(script),
      });
    if (!target.href.startsWith(url + "demos/")) return route.continue();
    const name = target.pathname.split("/").at(-1);
    requested.add(name);
    if (name === "retry.mp4" && corrupt)
      return route.fulfill({ contentType: types.mp4, body: "invalid" });
    const ext = name.split(".").at(-1);
    const buffer = files[ext];
    const range = route.request().headers().range;
    const part = rangeOf(range, buffer.length);
    if (!part) return route.fulfill({ status: 416 });
    const { start, end } = part;
    const headers = { "Accept-Ranges": "bytes" };
    if (range)
      headers["Content-Range"] =
        "bytes " + start + "-" + end + "/" + buffer.length;
    return route.fulfill({
      status: range ? 206 : 200,
      headers,
      contentType: types[ext],
      body: buffer.subarray(start, end + 1),
    });
  });
  return {
    steps,
    errors,
    requested,
    repair() {
      corrupt = false;
    },
  };
}
async function checkPlayback(page, steps) {
  const video = page.locator(".screen video");
  const slider = page.getByRole("slider", { disabled: false });
  const button = (name) => page.getByRole("button", { name, exact: true });
  await slider.waitFor();
  await video.scrollIntoViewIfNeeded();
  const props = await video.evaluate((el) => [
    el.paused,
    el.muted,
    el.playsInline,
    el.preload,
    el.width,
    el.height,
    el.parentNode.style.aspectRatio,
  ]);
  assert.deepEqual(props, [
    true,
    true,
    true,
    "metadata",
    320,
    180,
    "320 / 180",
  ]);
  const paused = (value) =>
    page.waitForFunction(
      (value) => document.querySelector(".screen video").paused === value,
      value,
    );
  await button("播放").click();
  await paused(false);
  await slider.focus();
  await paused(true);
  await slider.press("Home");
  for (let i = 0; i < 4; i++) await slider.press("ArrowRight");
  await page.waitForFunction(() => {
    const media = document.querySelector(".screen video");
    return !media.seeking && Math.abs(media.currentTime - 4) < 0.05;
  });
  assert.equal(
    await slider.getAttribute("aria-valuetext"),
    "00:04 / 00:08，" + steps[2].label,
  );
  await button("重新播放").click();
  await paused(false);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      value: true,
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
    delete document.hidden;
  });
  await paused(true);
  await button("播放").click();
  await paused(false);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await paused(true);
  await button("放大查看").click();
  const dialog = page.getByRole("dialog");
  await dialog.locator("video").evaluate(async (media) => {
    await media.play();
    Object.defineProperty(document, "hidden", {
      value: true,
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
    delete document.hidden;
  });
  assert(await dialog.locator("video").evaluate((media) => media.paused));
  assert.equal(
    await dialog.locator("a[target]").getAttribute("rel"),
    "noopener noreferrer",
  );
  assert.equal(await dialog.locator("a[download]").count(), 1);
  await page.mouse.click(3, 3);
  await dialog.waitFor({ state: "hidden" });
  await button("查看动图").click();
  await dialog.locator("img").evaluate((image) => image.decode());
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
}
/** 切换主题、断点或场景后只加载对应视频和封面。损坏视频不允许留下失效链接。 */
export async function verifyPlayer(browser, url) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 960 },
    reducedMotion: "reduce",
    colorScheme: "light",
  });
  page.setDefaultTimeout(6000);
  try {
    const { steps, requested, repair, errors } = await watchRequests(page, url);
    await page.goto(url);
    const slider = page.getByRole("slider", { disabled: false });
    const ready = async (name, ext = "mp4") => {
      await page
        .locator('.screen video[src="./demos/' + name + "." + ext + '"]')
        .waitFor();
      await slider.waitFor();
      assert.deepEqual(requested, new Set([name + ".jpg", name + "." + ext]));
      requested.clear();
    };
    await ready("day");
    await checkPlayback(page, steps);
    assert(requested.has("day.gif"));
    assert([...requested].every((name) => name.startsWith("day.")));
    requested.clear();
    await page.emulateMedia({
      colorScheme: "dark",
      reducedMotion: "no-preference",
    });
    await ready("night", "webm");
    await page.locator(".screen video").scrollIntoViewIfNeeded();
    await page.waitForFunction(
      () => !document.querySelector(".screen video").paused,
    );
    await page.getByText("放大查看").click();
    await page.waitForFunction(
      () => document.querySelector("dialog video")?.readyState >= 1,
    );
    assert([...requested].every((name) => name.startsWith("night.")));
    requested.clear();
    await page.setViewportSize({ width: 390, height: 844 });
    await ready("phone");
    assert.equal(await page.getByRole("dialog").count(), 0);
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    await page.getByRole("tab").nth(1).click();
    await page.getByRole("alert").waitFor();
    assert.equal(
      await page.locator(".player a,.player img,.player video").count(),
      0,
    );
    repair();
    assert.deepEqual(requested, new Set(["retry.jpg", "retry.mp4"]));
    requested.delete("retry.mp4");
    await page.getByText("重试").click();
    await ready("retry");
    await page.getByRole("tab").nth(2).click();
    assert.equal(await page.locator(".player").count(), 0);
    assert.equal(requested.size, 0);
    assert.deepEqual(errors, []);
    return {
      formats: ["MP4", "WebM", "GIF"],
      fixture: "临时纯色",
      checks:
        "按需加载、静态首帧、播放和定位、模拟隐藏与离屏暂停、弹窗及断点、失败重试",
    };
  } finally {
    await page.close();
  }
}
