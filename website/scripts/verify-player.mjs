/** 用发布目录的真实素材验收播放器。缺文件验证只操作独立临时副本，避免发布目录短暂失效。 */
import assert from "node:assert/strict";
import { cp, mkdtemp, readFile, rename, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
process.chdir(fileURLToPath(new URL("../", import.meta.url)));
const { scenes } = JSON.parse(
  await readFile("src/features/demos/catalog.json", "utf8"),
);
const displays = {
  desktop: { width: 1440, height: 960 },
  mobile: { width: 390, height: 844 },
};
const button = (page, name) => page.getByRole("button", { name, exact: true });
const videoSelector = ".screen video";
async function ready(page, clip) {
  await page.getByRole("slider", { disabled: false }).waitFor();
  await page.waitForFunction((src) => {
    const media = document.querySelector(".screen video");
    return (
      media?.currentSrc.endsWith("/" + src) &&
      media.readyState >= 1 &&
      !media.seeking
    );
  }, clip.src);
}
async function paused(page, value) {
  await page.waitForFunction(
    (value) => document.querySelector(".screen video")?.paused === value,
    value,
  );
}
async function switchTheme(page, theme) {
  await page.getByRole("button", { name: /切换主题/ }).click();
  await button(page, theme === "dark" ? "深色" : "浅色").click();
}
async function inspectClip(page, scene, device, theme, evidence) {
  const video = page.locator(videoSelector);
  const slider = page.getByRole("slider");
  const clip = scene.recordings[device][theme];
  const tab = page.locator("#" + scene.id + "-tab");
  assert(
    (await tab.getAttribute("aria-label")).includes(
      (await tab.innerText()).trim(),
    ),
  );
  await tab.click();
  await ready(page, clip);
  await video.scrollIntoViewIfNeeded();
  assert.deepEqual(
    await video.evaluate((el) => [
      el.paused,
      el.muted,
      el.playsInline,
      el.preload,
      el.videoWidth,
      el.videoHeight,
      el.parentElement.style.aspectRatio,
    ]),
    [
      true,
      true,
      true,
      "metadata",
      clip.width,
      clip.height,
      clip.width + " / " + clip.height,
    ],
  );
  await button(page, "播放").click();
  await paused(page, false);
  await page.waitForFunction(
    () => document.querySelector(".screen video").currentTime > 0.2,
  );
  await slider.focus();
  await paused(page, true);
  await slider.press("Home");
  const point = Math.ceil(clip.starts[2]);
  for (let i = 0; i < point; i++) await slider.press("ArrowRight");
  await page.waitForFunction((time) => {
    const media = document.querySelector(".screen video");
    return !media.seeking && Math.abs(media.currentTime - time) < 0.05;
  }, point);
  assert(
    (await slider.getAttribute("aria-valuetext")).endsWith(
      scene.steps[2].label,
    ),
  );
  await page
    .locator(".player")
    .evaluate((el) => el.scrollIntoView({ block: "center" }));
  await page.screenshot({
    path: join(evidence, scene.id + "-" + device + "-" + theme + ".png"),
  });
  const opposite = theme === "dark" ? "light" : "dark";
  for (const variant of [opposite, theme]) {
    await switchTheme(page, variant);
    await ready(page, scene.recordings[device][variant]);
    assert(
      Math.abs((await video.evaluate((el) => el.currentTime)) - point) < 0.05,
    );
  }
  await button(page, "重新播放").click();
  await paused(page, false);
  await page.locator("footer").scrollIntoViewIfNeeded();
  await paused(page, true);
  const dialog = page.getByRole("dialog");
  await button(page, "放大查看").click();
  assert(await dialog.locator("video").evaluate((el) => el.paused));
  assert.equal(
    await dialog.locator("a[download]").getAttribute("href"),
    "./demos/" + clip.src,
  );
  await page.keyboard.press("Escape");
  if (clip.animation) {
    await button(page, "查看动图").click();
    const img = dialog.locator("img");
    assert.equal(await img.getAttribute("src"), "./demos/" + clip.poster);
    await button(page, "播放动图").click();
    await img.evaluate((el) => el.decode());
    assert.equal(await img.getAttribute("src"), "./demos/" + clip.animation);
    assert.equal(
      await dialog.locator("a[download]").getAttribute("href"),
      "./demos/" + clip.animation,
    );
    await button(page, "停止动图").click();
    await button(page, "关闭预览").click();
  }
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
    0,
  );
  return { src: clip.src, seek: point, chapter: scene.steps[2].label };
}
async function verifyRetries(browser) {
  const dir = await mkdtemp(join(tmpdir(), "jianhao-player-"));
  const page = await browser.newPage({
    viewport: displays.desktop,
    colorScheme: "light",
    reducedMotion: "reduce",
  });
  const clip = scenes[0].recordings.desktop.light;
  const path = (name) => join(dir, "demos", name);
  try {
    await cp("dist", dir, { recursive: true });
    await rename(path(clip.src), path("held.mp4"));
    await page.goto(pathToFileURL(join(dir, "index.html")).href);
    await page.getByRole("alert").waitFor();
    assert.equal(await page.locator(".controls").count(), 0);
    await rename(path("held.mp4"), path(clip.src));
    await button(page, "重试").click();
    await ready(page, clip);
    if (clip.animation) {
      const media = await page.locator(videoSelector).elementHandle();
      await rename(path(clip.animation), path("held.webp"));
      await button(page, "查看动图").click();
      await button(page, "播放动图").click();
      const dialog = page.getByRole("dialog");
      await dialog.getByRole("alert").waitFor();
      assert(await media.evaluate((el) => el.isConnected));
      await rename(path("held.webp"), path(clip.animation));
      await button(page, "重试预览").click();
      await dialog.locator("img").evaluate((el) => el.decode());
      assert(await media.evaluate((el) => el.isConnected));
    }
  } finally {
    await page.close();
    await rm(dir, { recursive: true, force: true });
  }
}
/** 检查每条真实视频、跨主题定位与离屏暂停，按需加载预览，并单独验证两种重试。 */
export async function verifyPlayer(browser, url, evidence) {
  const results = [];
  for (const [device, viewport] of Object.entries(displays))
    for (const theme of ["light", "dark"]) {
      const page = await browser.newPage({
        viewport,
        colorScheme: theme,
        isMobile: device === "mobile",
        hasTouch: device === "mobile",
        reducedMotion: "reduce",
      });
      page.setDefaultTimeout(7500);
      const errors = [];
      const assets = new Set();
      page.on("pageerror", (e) => errors.push(e.message));
      page.on("console", (m) => {
        if (m.type() === "error") errors.push(m.text());
      });
      page.on("response", (res) => {
        if (res.status() >= 400) errors.push(res.status() + " " + res.url());
      });
      page.on("request", (req) => {
        const target = new URL(req.url());
        if (target.origin !== new URL(url).origin) errors.push(target.href);
        if (target.pathname.includes("/demos/"))
          assets.add(target.pathname.split("/").at(-1));
      });
      try {
        await page.goto(url);
        const initial = scenes[0].recordings[device][theme];
        await ready(page, initial);
        assert.deepEqual(assets, new Set([initial.src, initial.poster]));
        for (const scene of scenes)
          results.push(await inspectClip(page, scene, device, theme, evidence));
        await page.emulateMedia({ reducedMotion: "no-preference" });
        await page.getByRole("tab").first().click();
        await page.locator(videoSelector).scrollIntoViewIfNeeded();
        await paused(page, false);
        await page.emulateMedia({ reducedMotion: "reduce" });
        await paused(page, true);
        assert.deepEqual(errors, []);
      } finally {
        await page.close();
      }
    }
  await verifyRetries(browser);
  return results;
}
