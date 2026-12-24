/** 用本机 Chrome 验收生产页面。分开记录正常访问、减弱动态和独立故障注入。 */
import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "playwright-core";
import { preview } from "./preview.mjs";
import { verifyDemos, ready, linkName } from "./verify-player.mjs";
import { contrast } from "./contrast.mjs";

process.chdir(fileURLToPath(new URL("../", import.meta.url)));
const evidence =
  process.env.WEBSITE_EVIDENCE_DIR ||
  (await mkdtemp(join(tmpdir(), "jianhao-evidence-")));
const catalog = JSON.parse(
  await readFile("src/features/demos/catalog.json", "utf8"),
);
const views = [
  { width: 1440, height: 960 },
  { width: 390, height: 844 },
];
const local = pathToFileURL(resolve("dist/index.html")).href;
const failures = [];
const network = [];
const resources = new Set();
const checks = [];
async function watch(page, address) {
  const log = {
    address,
    viewport: page.viewportSize(),
    requests: [],
    responses: [],
  };
  network.push(log);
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
    log.responses.push([response.status(), response.url()]);
    if (response.status() >= 400)
      failures.push(response.status() + " " + response.url());
  });
  page.on("requestfailed", (request) => {
    const reason = request.failure()?.errorText;
    const url = request.url();
    failures.push(url + " " + reason);
  });
  page.on("request", (request) => {
    log.requests.push(request.url());
    if (!matches(request.url())) failures.push("超出预览来源 " + request.url());
  });
  return log;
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
        "a,button,h1,h2,h3,.process,#demos,textarea,.demo-image,.demo-actions,.summary,.hero,.header .wrap",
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
  await page.evaluate(() => document.fonts.ready);
  const sections = page.locator(".showcase section");
  assert.deepEqual(
    await sections.evaluateAll((nodes) => nodes.map((n) => n.id)),
    catalog.scenes.map((s) => s.id),
  );
  assert.equal(await page.locator("#demos a").count(), 4);
  assert(
    (await page.locator("#workspace-title").innerText()).includes(
      catalog.version,
    ),
  );
  const horizontal = await layout(page);
  const ratios = await contrast(page);
  checks.push({ mode, theme, viewport, horizontal, ratios });
  for (const [index, scene] of catalog.scenes.entries()) {
    const section = sections.nth(index);
    assert.equal(await section.locator("li").count(), scene.steps.length);
    const copy = await section.innerText();
    assert(copy.includes(scene.boundary));
    for (const step of scene.steps)
      assert(copy.includes(step.label) && copy.includes(step.detail));
    if (index > 0) {
      const link = await linkName(page, scene);
      await link.press("Enter");
      assert(page.url().endsWith("#" + scene.id));
    }
    await ready(page, scene.recordings[device][theme], "poster");
    await layout(page);
  }
  const access = page.locator(".access summary");
  await access.press("Enter");
  assert((await page.locator(".access").innerText()).includes("kimi-k3"));
  await layout(page);
  await access.press("Enter");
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
  await page.getByRole("navigation").getByText("企业保障").click();
  assert(page.url().endsWith("#capabilities"));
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
/** 首绘检查会重新打开页面。先逐节读完换色后的静帧，避免导航本身取消刚开始的懒加载。
 * 此处保持正常路径的网络失败零容忍，实际快速切换另外验证。
 */
async function finishPosters(page, theme) {
  const device = page.viewportSize().width <= 760 ? "mobile" : "desktop";
  for (const scene of catalog.scenes) {
    await ready(page, scene.recordings[device][theme], "poster");
  }
  await page.evaluate(() => window.scrollTo(0, 0));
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
  const log = await watch(page, address);
  await page.goto(address);
  await themeIs(page, "system", "light");
  await navigation(page, phone);
  await finishPosters(page, "light");
  await page.emulateMedia({ colorScheme: "dark" });
  await themeIs(page, "system", "dark");
  await finishPosters(page, "dark");
  for (const theme of ["light", "dark"]) {
    const opposite = theme === "light" ? "dark" : "light";
    await page.emulateMedia({ colorScheme: opposite });
    await choose(page, theme);
    await themeIs(page, theme, theme);
    await finishPosters(page, theme);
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
  await finishPosters(page, "light");
  assert(
    !log.requests.some((url) => url.endsWith("-loop.webp")),
    "减弱动态时不得自动请求动图",
  );
  await page.close();
}
async function edgeCases(browser, url) {
  const page = await browser.newPage({
    colorScheme: "dark",
    reducedMotion: "reduce",
  });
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
    320, 355, 360, 375, 390, 430, 760, 761, 768, 820, 860, 861, 900, 939, 940,
    941, 1024, 1080, 1081, 1091, 1280, 1440,
  ]) {
    await page.setViewportSize({ width, height: 900 });
    for (const scene of catalog.scenes) {
      if (scene.id !== "report") await linkName(page, scene);
      await ready(
        page,
        scene.recordings[width <= 760 ? "mobile" : "desktop"].light,
        "poster",
      );
      await layout(page);
    }
  }
  await page.emulateMedia({ reducedMotion: "no-preference" });
  for (const width of [1440, 760, 761, 390, 940]) {
    await page.setViewportSize({ width, height: 900 });
    const scene = catalog.scenes[0];
    await ready(
      page,
      scene.recordings[width <= 760 ? "mobile" : "desktop"].light,
      "animation",
    );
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
  // 同一静态素材经硬件缩放时，部分设备对文字边缘的取整会相差一个色阶。
  // 固定本机 Chrome 走 sRGB 软件合成，保留逐字节相等的截图断言。
  browser = await chromium.launch({
    channel: "chrome",
    args: ["--disable-gpu", "--force-color-profile=srgb"],
  });
  for (const [mode, address] of [
    ["http", url],
    ["file", local],
  ])
    for (const viewport of views) {
      await exercise(browser, mode, address, viewport);
      console.log("通过", mode, viewport);
    }
  await edgeCases(browser, url);
  const demos = await verifyDemos({
    browser,
    url,
    local,
    evidence,
    layout,
    choose,
    themeIs,
  });
  const summary = {
    chrome: browser.version(),
    url,
    resources: [...resources],
    failures,
    checks,
    network,
    demos,
  };
  await writeFile(
    join(evidence, "results.json"),
    JSON.stringify(summary, null, 2),
  );
  console.log(
    "Chrome",
    summary.chrome,
    "完成",
    checks.length,
    "组",
    demos.length,
    "组动图与错误恢复。异常",
    failures,
    "报告",
    evidence,
  );
  assert.equal(checks.length, 8);
  assert.equal(demos.length, 8);
  assert.deepEqual(failures, []);
} finally {
  await browser?.close();
  server.close();
}
