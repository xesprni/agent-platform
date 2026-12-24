/** 验收本地预览与录制的边界条件。只使用独立的回环服务和空白浏览器，绝不调用录制入口。 */
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { access, symlink, unlink } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { parsePort, preview } from "./preview.mjs";
import { options, withSession } from "./render.mjs";

process.chdir(fileURLToPath(new URL("../", import.meta.url)));
async function checkPreview() {
  for (const invalid of ["", "0", "9e3", "-1", "65536", "NaN", " 3000", "80px"])
    assert.throws(() => parsePort(invalid), RangeError);
  const { url, server } = await preview();
  try {
    const redirect = await fetch(url.slice(0, -1) + "?view=1", {
      redirect: "manual",
    });
    assert.equal(redirect.status, 308);
    assert.equal(
      redirect.headers.get("location"),
      new URL(url).pathname + "?view=1",
    );
    const head = await fetch(url, { method: "HEAD" });
    assert.equal(head.status, 200);
    assert.equal(head.headers.get("x-content-type-options"), "nosniff");
    assert.equal(await head.text(), "");
    const denied = await fetch(url, { method: "POST" });
    assert.equal(denied.status, 405);
    assert.equal(denied.headers.get("allow"), "GET, HEAD");
    const part = await fetch(url, { headers: { range: "bytes=0-2" } });
    assert.equal(part.status, 206);
    assert.equal(await part.text(), "<!d");
    const outside = await fetch(url, { headers: { range: "bytes=99999999-" } });
    assert.equal(outside.status, 416);
    const name = randomUUID() + ".html";
    const link = resolve("dist", name);
    await symlink(resolve("index.html"), link);
    try {
      assert.equal((await fetch(url + name)).status, 404);
    } finally {
      await unlink(link);
    }
    console.log(
      "预览端口、308、响应头、方法白名单、范围请求与越界软链接检查通过",
    );
  } finally {
    server.close();
  }
}
async function checkRecording() {
  const args = [
    "--theme",
    "dark",
    "--device",
    "desktop",
    "--scene",
    "report",
    "--base-url",
  ];
  for (const invalid of [
    "file:///",
    "https://192.0.2.1/",
    "http://user@localhost",
    "http://127.0.0.1/?secret=1",
  ])
    assert.throws(() => options([...args, invalid]));
  const valid = [...args, "http://127.0.0.1:4173/sandbox"];
  assert.equal(options(valid).base.pathname, "/sandbox/");
  for (const seconds of ["0", "121", "4.5"])
    assert.throws(() => options([...valid, "--seconds", seconds]));
  let folder, browser;
  await assert.rejects(
    withSession(
      { ...options(valid), headless: true },
      async ({ page, signal, temp }) => {
        folder = temp;
        browser = page.context().browser();
        await page.setContent("<script>throw new Error('故障注入')</script>");
        await page.waitForTimeout(100);
        signal.throwIfAborted();
      },
    ),
    /脚本异常/,
  );
  assert.equal(browser.isConnected(), false);
  await assert.rejects(access(folder), { code: "ENOENT" });
  console.log(
    "录制参数、空白页 pageerror 中止、浏览器关闭和临时帧清理检查通过",
  );
}
await checkPreview();
await checkRecording();
