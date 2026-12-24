/** 本机 Chrome 核验两种打开方式。正常路径检查网络、画面和交互，故障只注入隔离页面。 */
import assert from "node:assert/strict";
import { cp, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import { contrast } from "./contrast.mjs";

const { scenes } = JSON.parse(
  await readFile(
    new URL("../src/features/demos/catalog.json", import.meta.url),
    "utf8",
  ),
);
const displays = {
  desktop: { width: 1440, height: 960 },
  mobile: { width: 390, height: 844 },
};
const button = (scope, name) =>
  scope.getByRole("button", { name, exact: true });
const main = ".demo-image";
const popup = ".preview-image";
const hash = (bytes) => createHash("sha256").update(bytes).digest("hex");

export async function linkName(page, scene) {
  const link = page
    .locator("#demos")
    .getByRole("link", { name: scene.short, exact: true });
  assert(await link.isVisible());
  assert.equal(await link.getAttribute("aria-label"), null);
  assert.equal((await link.innerText()).trim(), scene.short);
  assert.equal(await link.getAttribute("href"), "#" + scene.id);
  return link;
}
function region(page, recording) {
  return page.locator("#" + recording.poster.split("-")[0]);
}
/** 只在当前图片真正解码完成后返回。检查清单、DOM 属性、布局预留和实际解码尺寸。 */
export async function ready(page, recording, key, box = main) {
  const container = region(page, recording).locator(box);
  await container.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const src = "./demos/" + recording[key];
  const img = container.locator('img.ready[src="' + src + '"]');
  await img.waitFor();
  const info = await img.evaluate(async (el) => {
    await el.decode();
    return {
      dimensions: [el.naturalWidth, el.naturalHeight],
      attributes: [el.getAttribute("width"), el.getAttribute("height")],
      source: el.currentSrc,
      aspect: el.parentElement.style.aspectRatio,
    };
  });
  assert.deepEqual(info.dimensions, [recording.width, recording.height]);
  assert.deepEqual(info.attributes, [
    String(recording.width),
    String(recording.height),
  ]);
  assert.equal(info.source, new URL(src, page.url()).href);
  if (box === main)
    assert.equal(info.aspect, recording.width + " / " + recording.height);
  assert.equal(await container.locator("img").count(), 1);
  return img;
}

function monitor(page, address) {
  const log = { requests: [], responses: [], errors: [] };
  const base = new URL(".", address).href;
  page.on("request", (req) => {
    log.requests.push(req.url());
    if (!req.url().startsWith(base)) log.errors.push("跨来源 " + req.url());
  });
  page.on("response", (res) => {
    log.responses.push([res.status(), res.url()]);
    if (res.status() >= 400) log.errors.push(res.status() + " " + res.url());
  });
  page.on("pageerror", (error) => log.errors.push(error.message));
  page.on("console", (m) => {
    if (m.type() === "error") log.errors.push(m.text());
  });
  page.on("requestfailed", (req) =>
    log.errors.push(req.url() + " " + req.failure()?.errorText),
  );
  return log;
}

async function checkPreview(page, recording, key) {
  const trigger = button(region(page, recording), "放大预览");
  const dialog = page.getByRole("dialog");
  const source = "./demos/" + recording[key];
  for (const close of ["Escape", "关闭预览"]) {
    await trigger.press("Enter");
    const enlarged = await ready(page, recording, key, popup);
    const previewBox = await enlarged.boundingBox();
    const stageBox = await region(page, recording).locator(main).boundingBox();
    assert(previewBox.width > stageBox.width, "预览应当放大实际界面");
    assert(
      Math.abs(
        (previewBox.width * recording.height) / recording.width -
          previewBox.height,
      ) < 1,
    );
    const area = dialog.getByRole("region", { name: "放大界面" });
    const canScroll = await area.evaluate(
      (el) => el.scrollHeight > el.clientHeight,
    );
    if (canScroll) {
      await area.press("End");
      await page.waitForFunction(
        () =>
          document.querySelector("dialog[open] .preview-image").scrollTop > 0,
      );
      await area.press("Home");
    }
    assert.equal(
      await dialog.locator("a[download]").getAttribute("href"),
      source,
    );
    assert.equal(
      await dialog.getByRole("link", { name: "查看原图" }).getAttribute("href"),
      source,
    );
    assert(await dialog.evaluate((el) => el.contains(document.activeElement)));
    if (close === "Escape") await page.keyboard.press(close);
    else await button(dialog, close).click();
    await dialog.waitFor({ state: "hidden" });
    await page.waitForFunction(() => !document.querySelector("dialog img"));
    assert(await trigger.evaluate((el) => el === document.activeElement));
  }
}

async function inspectMotion(page, config) {
  const { device, theme, mode, evidence, address, layout, choose, themeIs } =
    config;
  const label = [mode, device, theme].join("-");
  const log = monitor(page, address);
  const animations = () =>
    log.requests
      .filter((url) => url.endsWith("-loop.webp"))
      .map((url) => url.split("/").at(-1));
  await page.addInitScript(() => {
    window.shifts = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries())
        if (!entry.hadRecentInput)
          window.shifts.push({
            value: entry.value,
            sources: entry.sources.map((s) => ({
              node: s.node?.outerHTML?.slice(0, 100),
              from: s.previousRect.toJSON(),
              to: s.currentRect.toJSON(),
            })),
          });
    }).observe({ type: "layout-shift", buffered: true });
  });
  await page.goto(address);
  await themeIs(page, "system", theme);
  const initial = scenes[0].recordings[device][theme];
  const hero = region(page, initial);
  const first = hero.locator(".demo-image img.ready");
  await first.waitFor();
  const box = await first.boundingBox();
  assert(box.y < displays[device].height * 0.6, "首屏应展示工作台");
  await page.waitForTimeout(300);
  assert.deepEqual(animations(), [initial.animation]);
  const initialRequests = log.requests.slice();
  await page.evaluate(() => window.scrollTo(0, 0));

  const ratios = await contrast(page);
  const shots = [];
  for (const [index, scene] of scenes.entries()) {
    const recording = scene.recordings[device][theme];
    if (index > 0) await linkName(page, scene);
    const image = await ready(page, recording, "animation");
    assert.equal(
      await page.locator('.demo-image img[src$="-loop.webp"]').count(),
      1,
    );
    assert.deepEqual(
      animations(),
      scenes
        .slice(0, index + 1)
        .map((item) => item.recordings[device][theme].animation),
    );
    await layout(page);
    await page.mouse.move(0, 0);
    await page.waitForTimeout(300);
    const file = label + "-" + scene.id + ".png";
    const before = hash(await image.screenshot({ path: join(evidence, file) }));
    const bounds = await image.boundingBox();
    // 动图内有阅读停留，比较真实合成画面而非仅判断请求成功。
    await page.waitForTimeout(2700);
    let after = before;
    for (let attempt = 0; attempt < 10 && after === before; attempt++) {
      await page.waitForTimeout(360);
      after = hash(await image.screenshot());
    }
    assert.notEqual(after, before, recording.animation + " 画面无变化");
    assert.deepEqual(await image.boundingBox(), bounds);
    shots.push({ file, src: recording.animation, before, after, bounds });
  }
  const current = scenes.at(-1).recordings[device][theme];
  await checkPreview(page, current, "animation");
  const section = region(page, current);
  const original = section.getByRole("link", { name: "查看原图" });
  assert.equal(
    await original.getAttribute("href"),
    "./demos/" + current.animation,
  );
  const popupPage = page.waitForEvent("popup");
  await original.click();
  const source = await popupPage;
  await source.waitForLoadState();
  assert.equal(
    source.url(),
    new URL("demos/" + current.animation, address).href,
  );
  assert.equal(
    await source.locator("img").evaluate((el) => el.naturalWidth),
    current.width,
  );
  await source.close();
  await button(section, "暂停为静帧").press("Enter");
  const still = await ready(page, current, "poster");
  await page.waitForTimeout(300);
  await page.waitForFunction(
    () =>
      getComputedStyle(document.querySelector("#update .demo-image img"))
        .opacity === "1",
  );
  await still.evaluate(async (el) => {
    await Promise.all(
      el.getAnimations().map((animation) => animation.finished),
    );
    await new Promise((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(resolve)),
    );
  });
  // 从独立原图页返回时，Chrome 可能异步替换预览图层。等合成稳定，再跨越实录
  // 的最长连续静止时间比较两次完整截图，避免短时间内动图未变化造成误判。
  await page.waitForTimeout(4500);
  const stillBox = await still.boundingBox();
  const hash1 = hash(
    await page.screenshot({
      clip: stillBox,
    }),
  );
  await page.waitForTimeout(3100);
  assert.deepEqual(await still.boundingBox(), stillBox);
  assert.equal(
    hash(
      await page.screenshot({
        clip: stillBox,
      }),
    ),
    hash1,
  );
  await checkPreview(page, current, "poster");
  await page.locator("footer").scrollIntoViewIfNeeded();
  await page.waitForTimeout(250);
  await ready(page, current, "poster");
  await page.waitForTimeout(250);
  assert.equal(
    await section.locator('img[src$="-loop.webp"]').count(),
    0,
    "用户暂停应在滚动后保持",
  );
  await button(section, "播放动图").click();
  await ready(page, current, "animation");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await ready(page, current, "poster");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await ready(page, current, "animation");
  const opposite = theme === "light" ? "dark" : "light";
  const other = scenes.at(-1).recordings[device][opposite];
  const beforeChange = animations().length;
  await page.emulateMedia({ colorScheme: opposite });
  await themeIs(page, "system", opposite);
  await ready(page, other, "animation");
  assert.deepEqual(animations().slice(beforeChange), [other.animation]);
  await page.evaluate(() => window.scrollTo(0, 0));
  const oppositeHero = scenes[0].recordings[device][opposite];
  await ready(page, oppositeHero, "animation");
  await choose(page, theme);
  await themeIs(page, theme, theme);
  await ready(page, initial, "animation");
  await choose(page, "system");
  await themeIs(page, "system", opposite);
  await ready(page, oppositeHero, "animation");
  await page.locator("footer").scrollIntoViewIfNeeded();
  await page
    .locator('.demo-image img[src$="-loop.webp"]')
    .waitFor({ state: "detached" });
  await page.emulateMedia({ colorScheme: theme });
  await themeIs(page, "system", theme);
  // 快速跳转不能让旧图片的完成事件覆盖最终选中的组合。
  await page.evaluate(() => {
    for (const el of document.querySelectorAll(".demo-image"))
      el.scrollIntoView({ block: "center" });
    window.scrollTo(0, 0);
  });
  await ready(page, initial, "animation");
  await page.evaluate(() => window.scrollTo(0, 0));
  for (const scene of scenes) {
    const selected = scene.recordings[device][theme];
    const expected =
      scene.id === "report" ? selected.animation : selected.poster;
    assert.equal(
      await page
        .locator("#" + scene.id + " .demo-image img")
        .getAttribute("src"),
      "./demos/" + expected,
    );
  }
  await page.waitForTimeout(400);
  await page.screenshot({
    path: join(evidence, label + "-full.png"),
    fullPage: true,
  });
  assert(
    await page.evaluate(() =>
      Array.from(document.images).every(
        (img) => img.complete && img.naturalWidth > 0,
      ),
    ),
  );
  const shifts = await page.evaluate(() => window.shifts);
  assert.deepEqual(shifts, []);
  assert.deepEqual(log.errors, []);
  return { label, initialRequests, log, shots, ratios, shifts };
}

/** 真实文件模式在专属副本中移走并恢复资源，HTTP 在专属页面中模拟一次缺失。 */
async function verifyRetries(browser, config) {
  const { mode, device, theme, options, address, evidence } = config;
  const page = await browser.newPage({ ...options, reducedMotion: "reduce" });
  const recording = scenes[0].recordings[device][theme];
  const dir = await mkdtemp(join(tmpdir(), "jianhao-missing-"));
  const local = mode === "file";
  const target = local ? pathToFileURL(join(dir, "index.html")).href : address;
  const log = monitor(page, target);
  const section = region(page, recording);
  const failures = [];
  async function withMissing(name, attempt) {
    const path = join(dir, "demos", name);
    if (local) await rename(path, path + ".held");
    else
      await page.route(
        new URL("demos/" + name, address).href,
        (route) => route.fulfill({ status: 404 }),
        { times: 1 },
      );
    try {
      await attempt();
      failures.push(name);
    } finally {
      if (local) await rename(path + ".held", path);
    }
  }
  try {
    if (local) await cp("dist", dir, { recursive: true });
    await withMissing(recording.poster, async () => {
      await page.goto(target);
      await section.locator(main).scrollIntoViewIfNeeded();
      await section.locator(main).getByRole("alert").waitFor();
    });
    await button(page, "重试").click();
    const img = await ready(page, recording, "poster");
    const node = await img.elementHandle();
    await checkPreview(page, recording, "poster");
    assert(!log.requests.some((url) => url.endsWith("-loop.webp")));
    await withMissing(recording.animation, async () => {
      await button(section, "放大预览").click();
      const dialog = page.getByRole("dialog");
      await button(dialog, "播放动图").click();
      await dialog.getByRole("alert").waitFor();
      assert.equal(await section.locator(main).getByRole("alert").count(), 0);
      assert(await node.evaluate((el) => el.isConnected));
    });
    await button(page, "重试预览").click();
    await ready(page, recording, "animation", popup);
    assert(await node.evaluate((el) => el.isConnected));
    await button(page.getByRole("dialog"), "暂停为静帧").click();
    await ready(page, recording, "poster", popup);
    await page.keyboard.press("Escape");
    await button(section, "播放动图").click();
    await ready(page, recording, "animation");
    await page.locator("footer").scrollIntoViewIfNeeded();
    await page
      .locator('.demo-image img[src$="-loop.webp"]')
      .waitFor({ state: "detached" });
    await ready(page, recording, "animation");
    await button(section, "暂停为静帧").click();
    await ready(page, recording, "poster");
    assert.equal(await page.getByRole("alert").count(), 0);
    assert.equal(failures.length, 2);
    assert.deepEqual(
      [...new Set(log.requests.filter((url) => url.endsWith("-loop.webp")))],
      [new URL("demos/" + recording.animation, target).href],
    );
    await writeFile(
      join(evidence, [mode, device, theme, "faults.json"].join("-")),
      JSON.stringify({ failures, log }, null, 2),
    );
  } finally {
    await page.close();
    await rm(dir, { recursive: true, force: true });
  }
}

export async function verifyDemos(config) {
  const results = [];
  for (const [mode, address] of [
    ["http", config.url],
    ["file", config.local],
  ]) {
    // 同一种访问方式最多四个独立上下文，完成该组后再测另一种来源。
    const variants = Object.entries(displays).flatMap(([device, viewport]) =>
      ["light", "dark"].map((theme) => ({ device, viewport, theme })),
    );
    const checks = await Promise.allSettled(
      variants.map(async ({ device, viewport, theme }) => {
        const options = {
          viewport,
          colorScheme: theme,
          isMobile: device === "mobile",
          hasTouch: device === "mobile",
        };
        const input = { ...config, mode, address, device, theme, options };
        const page = await config.browser.newPage(options);
        page.setDefaultTimeout(9000);
        let result;
        try {
          result = await inspectMotion(page, input);
        } finally {
          await page.close();
        }
        await verifyRetries(config.browser, input);
        console.log("实录、网络与独立重试通过", mode, device, theme);
        return result;
      }),
    );
    for (const check of checks) {
      if (check.status === "rejected") throw check.reason;
      results.push(check.value);
    }
  }
  return results;
}
