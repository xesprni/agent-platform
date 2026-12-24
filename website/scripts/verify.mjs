/** 用本机 Chrome 验收生产页面。无媒体时检查流程与接入条件，有媒体时只允许当前组合的资源。 */
import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "playwright-core";
import { preview } from "./preview.mjs";
import { verifyPlayer } from "./verify-player.mjs";
import { contrast } from "./contrast.mjs";

process.chdir(fileURLToPath(new URL("../", import.meta.url)));
const evidence = process.env.WEBSITE_EVIDENCE_DIR || ".evidence/phase3";
const catalog = JSON.parse(
  await readFile("src/features/demos/catalog.json", "utf8"),
);
const views = [
  { width: 1440, height: 960 },
  { width: 390, height: 844 },
];
const local = pathToFileURL(resolve("dist/index.html")).href;
const failures = [];
const canceledMedia = [];
const resources = new Set();
const checks = [];
async function watch(page, address) {
  const allowed = new URL(address);
  const matches = (raw) => {
    const candidate = new URL(raw);
    if (candidate.protocol === "blob:")
      return candidate.origin === allowed.origin;
    return allowed.protocol === "file:"
      ? candidate.href.startsWith(new URL(".", local).href)
      : candidate.origin === allowed.origin;
  };
  page.setDefaultTimeout(8000);
  page.on("pageerror", (error) => failures.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error")
      failures.push(message.location().url + " " + message.text());
  });
  page.on("response", (response) => {
    if (response.status() >= 400)
      failures.push(response.status() + " " + response.url());
  });
  page.on("requestfailed", (request) => {
    const reason = request.failure()?.errorText;
    // 换源或卸载播放器时，Chrome 会取消剩余分段读取。单列取消的文件，要求每个文件均有真实播放证据。
    const url = request.url();
    if (
      matches(url) &&
      request.resourceType() === "media" &&
      reason === "net::ERR_ABORTED" &&
      url.endsWith(".mp4")
    ) {
      canceledMedia.push(new URL(url).pathname.split("/").at(-1));
      return;
    }
    failures.push(url + " " + reason);
  });
  page.on("request", (request) => {
    if (!matches(request.url())) failures.push("超出预览来源 " + request.url());
  });
}
async function themeIs(page, mode, theme) {
  await page.waitForFunction(
    ({ mode, theme }) => {
      const root = document.documentElement;
      return (
        root.dataset.mode === mode &&
        root.dataset.theme === theme &&
        root.style.colorScheme === theme &&
        [root, document.querySelector("textarea")].every(
          (el) => el && getComputedStyle(el).colorScheme === theme,
        )
      );
    },
    { mode, theme },
  );
}
async function choose(page, mode) {
  const labels = { system: "跟随系统", light: "浅色", dark: "深色" };
  const trigger = page.getByRole("button", { name: /切换主题/ });
  await trigger.press("Enter");
  const panel = page.getByRole("group", { name: "主题偏好" });
  const choice = panel.getByRole("button", { name: labels[mode] });
  assert((await choice.boundingBox()).height >= 44);
  await choice.press("Enter");
  assert(await trigger.evaluate((el) => el === document.activeElement));
}
async function layout(page) {
  const bounds = await page.evaluate(() => {
    const overflow = [
      ...document.querySelectorAll(
        "a,button,h1,h2,h3,.process,.switcher,textarea,.recording-plan,.assurances,.hero,.header .wrap",
      ),
    ]
      .filter((el) => {
        if (!el.getClientRects().length || el.classList.contains("sr-only"))
          return false;
        const rect = el.getBoundingClientRect();
        return (
          rect.left < -1 ||
          rect.right > innerWidth + 1 ||
          (el.scrollWidth > el.clientWidth + 1 &&
            getComputedStyle(el).display !== "inline")
        );
      })
      .map((el) => el.className || el.tagName);
    const touch =
      innerWidth <= 860
        ? [...document.querySelectorAll("a,button")]
            .filter((el) => {
              const box = el.getBoundingClientRect();
              return (
                !el.classList.contains("sr-only") &&
                box.width &&
                (box.width < 44 || box.height < 44)
              );
            })
            .map((el) => el.textContent)
        : [];
    return {
      horizontal: document.documentElement.scrollWidth - innerWidth,
      overflow,
      touch,
    };
  });
  assert.deepEqual(
    bounds,
    { horizontal: 0, overflow: [], touch: [] },
    JSON.stringify({ width: page.viewportSize().width, bounds }),
  );
  return bounds.horizontal;
}
async function inspect(page, { viewport, mode, theme }) {
  const phone = viewport.width <= 760;
  const device = phone ? "mobile" : "desktop";
  await themeIs(page, theme, theme);
  const tabs = page.getByRole("tab");
  assert.equal(await tabs.count(), 4);
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all(Array.from(document.images, (image) => image.decode()));
  });
  await page.mouse.move(0, 0);
  await page.evaluate(() => window.scrollTo(0, 0));
  if (mode === "http")
    await page.screenshot({
      path: `${evidence}/${device}-${theme}.png`,
      fullPage: true,
    });
  const horizontal = await layout(page);
  const ratios = await contrast(page);
  checks.push({ mode, theme, viewport, horizontal, ratios });
  for (const [index, scene] of catalog.scenes.entries()) {
    const tab = tabs.nth(index);
    await tab.click();
    assert.equal(await tab.getAttribute("aria-selected"), "true");
    const panel = page.getByRole("tabpanel");
    assert.equal(await panel.locator("li").count(), scene.steps.length);
    assert((await panel.innerText()).includes(scene.boundary));
    const clip = scene.recordings[device]?.[theme];
    if (!clip) {
      assert.equal(
        await panel.locator("video, img, a, button, input").count(),
        0,
      );
      assert((await panel.innerText()).includes(catalog.version));
      for (const step of scene.steps)
        assert((await panel.innerText()).includes(step.page));
    } else {
      await panel.getByRole("slider", { disabled: false }).waitFor();
      assert.equal(
        await panel.locator("video").getAttribute("src"),
        "./demos/" + clip.src,
      );
    }
    await layout(page);
  }
  await page.keyboard.press("ArrowRight");
  assert.equal(await tabs.first().getAttribute("aria-selected"), "true");
  await page.keyboard.press("End");
  await page.keyboard.press("ArrowLeft");
  assert.equal(await tabs.nth(2).getAttribute("aria-selected"), "true");
  await page.keyboard.press("Home");
}
async function navigation(page, phone) {
  await page.keyboard.press("Tab");
  assert(
    await page
      .locator(".skip")
      .evaluate(
        (el) =>
          el === document.activeElement &&
          el.getBoundingClientRect().width > 44,
      ),
  );
  await page.keyboard.press("Enter");
  assert(
    await page.locator("main").evaluate((el) => el === document.activeElement),
  );
  if (phone) {
    await page.locator(".header .brand").focus();
    for (const selector of [
      ".theme-switch>button",
      ".header .default",
      ".header .menu",
    ]) {
      await page.keyboard.press("Tab");
      assert(
        await page
          .locator(selector)
          .evaluate((el) => el === document.activeElement),
      );
    }
    const trigger = page.locator(".menu");
    await trigger.press("Enter");
    await layout(page);
    await page.keyboard.press("Tab");
    assert(
      await page
        .locator("#links a")
        .first()
        .evaluate((el) => el === document.activeElement),
    );
    await page.keyboard.press("Escape");
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
    await trigger.click();
    await page.mouse.click(12, 380);
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
    await trigger.click();
  }
  await page.getByRole("navigation").getByText("安全与隐私").click();
  assert(page.url().endsWith("#security"));
  await page.locator("header").getByText("联系咨询").click();
  const notes = "按月复核并交付简报";
  await page.getByRole("button", { name: "多助手协作" }).click();
  await page.getByRole("textbox").fill(notes);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载咨询单" }).click();
  const text = await readFile(await (await download).path(), "utf8");
  assert(text.includes(notes) && text.includes("多助手协作"));
  // 用隔离替身验证两个返回分支，避免覆盖机器上的剪贴板。
  for (const allowed of [true, false]) {
    await page.evaluate(
      (allowed) =>
        Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: {
            async writeText(value) {
              if (!allowed) throw new Error("禁止复制");
              window.copied = value;
            },
          },
        }),
      allowed,
    );
    await page.getByRole("button", { name: "复制内容" }).click();
    await page
      .getByRole("status")
      .getByText(allowed ? "已复制咨询单" : "浏览器未允许复制")
      .waitFor();
    if (allowed)
      assert.equal(await page.evaluate(() => window.copied), text.trimStart());
  }
  await page.getByText("回到顶部").click();
}
async function exercise(browser, mode, address, viewport) {
  const phone = viewport.width === 390;
  const page = await browser.newPage({
    viewport,
    colorScheme: "light",
    isMobile: phone,
    hasTouch: phone,
    reducedMotion: "reduce",
  });
  await watch(page, address);
  await page.goto(address);
  await themeIs(page, "system", "light");
  await navigation(page, phone);
  await page.emulateMedia({ colorScheme: "dark" });
  await themeIs(page, "system", "dark");
  for (const theme of ["light", "dark"]) {
    const opposite = theme === "light" ? "dark" : "light";
    await page.emulateMedia({ colorScheme: opposite });
    await choose(page, theme);
    await themeIs(page, theme, theme);
    // 在应用代码执行前检查同步脚本已覆盖与用户选择相反的系统偏好。
    await page.route(
      new URL("app.js", address).href,
      async (route) => {
        assert.equal(
          await page.evaluate(() => document.documentElement.dataset.theme),
          theme,
        );
        return route.continue();
      },
      { times: 1 },
    );
    await page.goto(address);
    await inspect(page, { viewport, mode, theme });
  }
  await choose(page, "system");
  await themeIs(page, "system", "light");
  await page.close();
}
async function edgeCases(browser, url) {
  const page = await browser.newPage({ colorScheme: "dark" });
  await watch(page, url);
  await page.addInitScript(() =>
    Object.defineProperty(window, "localStorage", {
      get() {
        throw new Error("模拟存储受限");
      },
    }),
  );
  await page.goto(url);
  await themeIs(page, "system", "dark");
  await choose(page, "light");
  await themeIs(page, "light", "light");
  for (const width of [
    320, 360, 375, 430, 760, 768, 820, 860, 861, 1024, 1091, 1280,
  ]) {
    await page.setViewportSize({ width, height: 900 });
    for (const tab of await page.getByRole("tab").all()) {
      await tab.click();
      await layout(page);
    }
  }
  await page.close();
  const context = await browser.newContext({ colorScheme: "light" });
  const first = await context.newPage();
  const second = await context.newPage();
  for (const tab of [first, second]) {
    await watch(tab, url);
    await tab.goto(url);
  }
  await choose(first, "dark");
  await themeIs(second, "dark", "dark");
  await first.evaluate(() => localStorage.clear());
  await themeIs(second, "system", "light");
  await context.close();
}
await mkdir(evidence, { recursive: true });
const { server, url } = await preview();
server.on("request", (request, response) =>
  response.on("finish", () => {
    resources.add(response.statusCode + " " + request.url);
    if (response.statusCode >= 400)
      failures.push(response.statusCode + " " + request.url);
  }),
);
let browser;
try {
  browser = await chromium.launch({ channel: "chrome" });
  for (const [mode, address] of [
    ["http", url],
    ["file", local],
  ])
    for (const viewport of views) {
      await exercise(browser, mode, address, viewport);
      console.log("通过", mode, viewport);
    }
  await edgeCases(browser, url);
  const player = await verifyPlayer(browser, url, evidence);
  const played = new Set(player.map((item) => item.src));
  for (const name of new Set(canceledMedia)) assert(played.has(name), name);
  const summary = {
    canceledMedia: {
      count: canceledMedia.length,
      files: [...new Set(canceledMedia)],
    },
    chrome: browser.version(),
    url,
    resources: [...resources],
    failures,
    checks,
    player,
  };
  await writeFile(evidence + "/results.json", JSON.stringify(summary, null, 2));
  console.log(summary);
  assert.deepEqual(failures, []);
} finally {
  await browser?.close();
  server.close();
}
