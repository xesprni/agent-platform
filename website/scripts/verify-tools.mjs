/** 验收本地预览与录制的边界条件。只使用独立的回环服务和空白浏览器，绝不调用录制入口。 */
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import {
  access,
  mkdir,
  mkdtemp,
  readFile,
  rm,
  symlink,
  unlink,
} from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { promisify } from "node:util";
import { execFile } from "node:child_process";
import { resolve } from "node:path";
import { parsePort, preview } from "./preview.mjs";
import { encodeFrames, options, withSession } from "./render.mjs";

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
    for (const file of [
      "report-desktop-light.webp",
      "report-desktop-light-loop.webp",
    ]) {
      const response = await fetch(url + "demos/" + file);
      assert.equal(response.status, 200);
      assert.equal(response.headers.get("content-type"), "image/webp");
      const bytes = Buffer.from(await response.arrayBuffer());
      assert.equal(
        bytes.length,
        Number(response.headers.get("content-length")),
      );
      assert.deepEqual(bytes, await readFile(resolve("public/demos", file)));
    }
    const name = randomUUID() + ".html";
    const link = resolve("dist", name);
    await symlink(resolve("index.html"), link);
    try {
      assert.equal((await fetch(url + name)).status, 404);
    } finally {
      await unlink(link);
    }
    console.log(
      "预览端口、308、响应头、方法白名单、WebP 完整内容与越界软链接检查通过",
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
    "http://0.0.0.0/",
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
        assert.equal(await page.evaluate(() => devicePixelRatio), 2);
        assert.deepEqual(page.viewportSize(), { width: 1440, height: 960 });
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

/** 直接使用同一份实录的真实帧覆盖编码与优化模式下的失败分支，不写回素材目录。 */
async function checkEncoding() {
  const temp = await mkdtemp(resolve(tmpdir(), "jianhao-encode-"));
  const run = promisify(execFile);
  const name = "report-mobile-light";
  try {
    await mkdir(resolve(temp, "review"));
    await run(
      "python3",
      [
        "-O",
        "-c",
        `
from itertools import islice
from pathlib import Path
import sys
from PIL import Image, ImageSequence
with Image.open(sys.argv[1]) as recording:
    for i, frame in enumerate(islice(ImageSequence.Iterator(recording), 48)):
        frame.save(Path(sys.argv[2]) / f"frame-{i}.png")
`,
        resolve("public/demos", name + "-loop.webp"),
        temp,
      ],
      { timeout: 30000 },
    );
    const frames = Array.from({ length: 48 }, (_, i) => ({
      file: "frame-" + i + ".png",
      time: (i * 1000) / 12,
    }));
    const config = { frames, end: 4000, temp, name };
    await assert.rejects(encodeFrames({ ...config, end: 0 }), /采样间隔/);
    await assert.rejects(
      encodeFrames({ ...config, name: "../" + name }),
      /名称/,
    );
    await encodeFrames(config);
    await run(
      "python3",
      [
        "-B",
        "-O",
        "-c",
        `
from pathlib import Path
import sys
from shutil import copytree
from PIL import Image
from media import verify_pair
root = Path(sys.argv[1]).resolve()
name = sys.argv[2]
for folder in ("public", "dist"):
    copytree(root / "review", root / folder / "demos")
clip = dict(poster=name + ".webp", animation=name + "-loop.webp", width=780, height=1688)
verify_pair(clip, name, {}, root=root)
for folder in ("public", "dist"):
    with Image.open(root / "frame-47.png") as other:
        other.save(root / folder / "demos" / clip["poster"], lossless=True)
try:
    verify_pair(clip, name, {}, root=root)
except ValueError as exc:
    if "首帧不匹配" not in str(exc):
        raise
else:
    raise RuntimeError("优化模式未拒绝不匹配的首帧")
`,
        temp,
        name,
      ],
      { cwd: resolve("scripts"), timeout: 30000 },
    );
    console.log("真实帧重编码、循环首尾及优化模式异常素材拒绝通过");
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
}
await checkPreview();
await checkRecording();
await checkEncoding();
