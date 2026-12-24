/** 使用系统 Chrome 访问真实生产文件。任何控制台错误、请求失败、越界或状态不符都令验收失败。 */
import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";
import { preview } from "./preview.mjs";

const views = [
  { width: 1440, height: 960 },
  { width: 390, height: 844 },
];
const cases = [
  { id: "report", time: 11.1, content: "确认发送", end: "已送达" },
  { id: "team", time: 6.5, content: "财务数据已交给文档助手", end: "已交付" },
  { id: "update", time: 15, content: "自动回滚", end: "复检通过" },
];
const evidence = ".evidence/chrome";
const failures = [];
const checks = [];
const requests = new Set();
const local = (relative) => pathToFileURL(resolve(relative)).href;
const image = (name) => `${evidence}/${name}.png`;
function watch(page) {
  page.setDefaultTimeout(8000);
  page.on("pageerror", (err) => failures.push(err.message));
  page.on("console", (message) => {
    if (message.type() === "error")
      failures.push(message.location().url + " " + message.text());
  });
  page.on("response", (response) => {
    if (response.status() >= 400)
      failures.push(response.status() + " " + response.url());
  });
  page.on("requestfailed", (request) =>
    failures.push(request.url() + " " + request.failure()?.errorText),
  );
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.protocol === "file:" || url.hostname === "127.0.0.1")
      requests.add(
        decodeURIComponent(url.pathname).split("/").pop() || "index",
      );
    else if (!["blob:", "data:"].includes(url.protocol))
      failures.push("非本地请求 " + url);
  });
}
async function layout(page, name) {
  const bounds = await page.evaluate(() => {
    const overflows = Array.from(
      document.querySelectorAll(
        ".frame,.detail,.workspace,.collaboration,.switcher,.brief,.controls,.bar,.notice,.network,.delivery,.node-text",
      ),
    )
      .filter(
        (element) =>
          element.scrollWidth > element.clientWidth + 1 ||
          element.scrollHeight > element.clientHeight + 1,
      )
      .map((el) => el.className);
    const clipped = [
      ...document.querySelectorAll(
        "main h1, .button, .brand, .frame strong, .frame small,.frame .metrics b,.frame .notice span,.capabilities h3",
      ),
    ]
      .filter(
        (el) =>
          el.getClientRects().length &&
          (el.getBoundingClientRect().left < -1 ||
            el.getBoundingClientRect().right > innerWidth + 1),
      )
      .map((el) => el.textContent);
    return {
      width: innerWidth,
      extra: document.documentElement.scrollWidth - innerWidth,
      overflows,
      clipped,
      controlsBottom: document
        .querySelector(".controls")
        .getBoundingClientRect().bottom,
    };
  });
  assert.equal(bounds.extra, 0, name);
  assert.deepEqual(bounds.overflows, [], name);
  assert.deepEqual(bounds.clipped, [], name);
  return bounds;
}
async function seek(page, time) {
  const slider = page.getByRole("slider");
  await slider.evaluate((el, time) => {
    const change = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    ).set;
    change.call(el, String(time));
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }, time);
  await page.getByRole("button", { name: "播放演示", exact: true }).waitFor();
  assert.equal(Number(await slider.inputValue()), time);
}

async function exercise(page, mode, viewport) {
  const mobile = viewport.width === 390;
  const prefix = `${mode}-${viewport.width}`;
  const tabs = page.getByRole("tab");
  const slider = page.getByRole("slider");
  await page.waitForFunction(
    () => document.querySelector("input")?.valueAsNumber > 0.2,
  );
  await page.getByRole("button", { name: "暂停演示" }).click();
  const paused = await slider.inputValue();
  await page.waitForTimeout(180);
  assert.equal(await slider.inputValue(), paused);
  await tabs.first().focus();
  await page.keyboard.press("End");
  assert.equal(await tabs.last().getAttribute("aria-selected"), "true");
  await page.keyboard.press("ArrowRight");
  assert.equal(await tabs.first().getAttribute("aria-selected"), "true");
  for (const [index, test] of cases.entries()) {
    await tabs.nth(index).click();
    await seek(page, test.time);
    const label = `${prefix}-${test.id}`;
    const frame = page.locator(".frame");
    assert((await frame.innerText()).includes(test.content), label);
    await page.evaluate(() => scrollTo(0, 0));
    await page.evaluate(() =>
      Promise.all(
        document.getAnimations().map((animation) => animation.finished),
      ),
    );
    const bounds = await layout(page, label);
    assert(bounds.controlsBottom <= viewport.height, label);
    await page.screenshot({ path: image(label) });
    if (mode === "http")
      await page.screenshot({ path: image(label + "-full"), fullPage: true });
    await slider.focus();
    await page.keyboard.press("End");
    assert((await frame.innerText()).includes(test.end), test.end);
    await page.getByRole("button", { name: "重新播放" }).click();
    await page.waitForFunction(
      () =>
        document.querySelector("input").valueAsNumber > 0.1 &&
        document.querySelector("input").valueAsNumber < 2,
    );
    await page.getByRole("button", { name: "查看动图" }).click();
    const dialog = page.getByRole("dialog");
    const img = dialog.locator("img");
    await img.evaluate(async (el) => await el.decode());
    const src = `./demos/${test.id}${mobile ? "-mobile" : ""}.webp`;
    assert.equal(await img.getAttribute("src"), src);
    assert.equal(await dialog.getByText("单独打开").getAttribute("href"), src);
    assert.equal(await dialog.getByText("下载 WebP").getAttribute("href"), src);
    assert.equal(
      await img.evaluate((el) => el.naturalWidth),
      mobile ? 720 : 1728,
    );
    if (mode === "http") {
      await page.screenshot({ path: image(label + "-webp") });
      const popup = page.waitForEvent("popup");
      await dialog.getByText("单独打开").click();
      const original = await popup;
      watch(original);
      await original.locator("img").evaluate((el) => el.decode());
      await original.close();
    }
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    assert(
      await page
        .getByRole("button", { name: "查看动图" })
        .evaluate((el) => el === document.activeElement),
    );
    checks.push({ label, ...bounds });
  }
  if (mobile) {
    const toggle = page.getByRole("button", { name: "展开导航" });
    await toggle.click();
    await page.keyboard.press("Escape");
    assert(await toggle.isVisible());
    await toggle.click();
  }
  await page.locator("nav").getByText("安全与隐私").click();
  assert(page.url().endsWith("#security"));
  await page.locator("header").getByText("联系咨询").click();
  assert(page.url().endsWith("#contact"));
  await page.getByRole("button", { name: "多助手协作" }).click();
  await page.getByRole("textbox").fill("周会需要月度简报");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载咨询单" }).click();
  const item = await download;
  const text = await readFile(await item.path(), "utf8");
  assert(text.includes("多助手协作") && text.includes("周会需要月度简报"));
  // 隔离剪贴板替身，验证成功和拒绝路径，不改动开发者的系统剪贴板。
  for (const allowed of [true, false]) {
    await page.evaluate(
      (allowed) =>
        Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: {
            async writeText(text) {
              if (!allowed) throw new Error("禁止复制");
              window.copied = text;
            },
          },
        }),
      allowed,
    );
    await page.getByRole("button", { name: "复制内容" }).click();
    await page
      .getByRole("status")
      .getByText(allowed ? "已复制咨询单" : "浏览器未允许复制", {
        exact: false,
      })
      .waitFor();
    if (allowed)
      assert.equal(await page.evaluate(() => window.copied), text.trimStart());
  }
  await layout(page, prefix + "-form");
  await page.getByText("回到顶部").click();
  assert.equal(await page.evaluate(() => window.scrollY), 0);
}
async function otherSizes(page) {
  for (const [width, height] of [
    [320, 680],
    [375, 812],
    [390, 844],
    [430, 932],
    [768, 1024],
    [820, 1120],
    [1024, 900],
    [1440, 960],
  ]) {
    await page.setViewportSize({ width, height });
    for (const [index, { id }] of cases.entries()) {
      await page.getByRole("tab").nth(index).click();
      const initial = await page.getByRole("slider").inputValue();
      await page.waitForTimeout(120);
      assert.equal(await page.getByRole("slider").inputValue(), initial);
      await layout(page, `dark-${width}-${id}`);
      if (width === 390 || width === 1440)
        await page.screenshot({
          path: image(`dark-${width}-${id}`),
          fullPage: index === 0,
        });
    }
  }
}
async function standalone(page, mobile) {
  for (const { id } of cases) {
    const name = id + (mobile ? "-mobile" : "");
    await page.goto(local("public/demos/" + name + ".webp"));
    const img = page.locator("img");
    await img.evaluate((el) => el.decode());
    const first = await page.screenshot();
    await page.waitForTimeout(2600);
    const second = await page.screenshot({ path: image("standalone-" + name) });
    assert(!first.equals(second), name + "未播放");
  }
}
await mkdir(evidence, { recursive: true });
const { server, url } = await preview();
const resources = new Set();
server.on("request", (req, res) => {
  res.on("finish", () => {
    resources.add(res.statusCode + " " + req.url);
    if (res.statusCode >= 400) failures.push(res.statusCode + " " + req.url);
  });
});
const browser = await chromium.launch({ channel: "chrome" });
try {
  for (const [mode, address] of [
    ["http", url],
    ["file", local("dist/index.html")],
  ]) {
    for (const viewport of views) {
      const mobile = viewport.width === 390;
      const page = await browser.newPage({
        viewport,
        colorScheme: "light",
        isMobile: mobile,
        hasTouch: mobile,
      });
      watch(page);
      await page.goto(address);
      await exercise(page, mode, viewport);
      console.log("通过", mode, viewport);
      if (mode === "file") await standalone(page, mobile);
      await page.close();
    }
  }
  const dark = await browser.newPage({
    reducedMotion: "reduce",
    colorScheme: "dark",
  });
  watch(dark);
  await dark.goto(url);
  await otherSizes(dark);
  await dark.close();
  const summary = {
    chrome: browser.version(),
    preview: url,
    requests: [...requests],
    resources: [...resources],
    failures,
    checks,
  };
  await writeFile(evidence + "/results.json", JSON.stringify(summary, null, 2));
  console.log(summary);
  assert.deepEqual(failures, []);
} finally {
  await browser.close();
  server.close();
}
