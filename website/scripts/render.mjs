/** 录制本机已整合平台的真实操作，登录过程不取帧。素材进入私有待审目录。 */
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, rm, rmdir, rename, readFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs, promisify } from "node:util";
import { createInterface } from "node:readline/promises";
import { setTimeout as delay } from "node:timers/promises";
import { chromium } from "playwright-core";

const root = fileURLToPath(new URL("../", import.meta.url));
const catalog = JSON.parse(
  await readFile(join(root, "src/features/demos/catalog.json"), "utf8"),
);
const frameRoot = join(root, ".frames");
const pending = join(root, ".recordings");
const devices = {
  desktop: { width: 1440, height: 960 },
  mobile: { width: 390, height: 844 },
};
const run = promisify(execFile);
const fps = 12;
// 相邻相同采样共用一帧。真实服务等待过长时缩短静止停顿，保留每次实际画面变化。
const maxHoldMs = 2500;
/** 只允许本机测试实例，必须明确指定端型、场景和主题。 */
export function options(args) {
  const { values } = parseArgs({
    args,
    options: {
      "base-url": { type: "string" },
      theme: { type: "string" },
      device: { type: "string" },
      scene: { type: "string" },
      seconds: { type: "string", default: "30" },
    },
  });
  const scene = catalog.scenes.find((item) => item.id === values.scene);
  const { theme, device } = values;
  if (
    !scene ||
    !Object.hasOwn(devices, device) ||
    !["light", "dark"].includes(theme) ||
    !values["base-url"]
  )
    throw new Error(
      "请指定 --base-url、--theme、--device 和 --scene，详见官网 README",
    );
  const base = new URL(values["base-url"]);
  if (
    !["http:", "https:"].includes(base.protocol) ||
    !["127.0.0.1", "localhost", "[::1]"].includes(base.hostname) ||
    base.username ||
    base.password ||
    base.search ||
    base.hash
  )
    throw new Error("只允许无凭据的本机测试服务地址");
  if (!base.pathname.endsWith("/")) base.pathname += "/";
  const seconds = Number(values.seconds);
  if (!Number.isInteger(seconds) || seconds < 3 || seconds > 120)
    throw new Error("录制时长必须为 3 至 120 秒");
  return { base, theme, device, scene, seconds };
}
/** 浏览器异常只中止当前工作，不在事件回调抛出。正常、异常及信号退出都释放专属目录。 */
export async function withSession({ device, theme, headless = false }, task) {
  const abort = new AbortController();
  const cancel = () => abort.abort(new Error("录制取消"));
  await mkdir(frameRoot, { recursive: true, mode: 0o700 });
  const temp = await mkdtemp(join(frameRoot, "capture-"));
  let browser;
  try {
    process.once("SIGINT", cancel);
    process.once("SIGTERM", cancel);
    browser = await chromium.launch({
      channel: "chrome",
      headless,
      handleSIGINT: false,
      handleSIGTERM: false,
    });
    const page = await browser.newPage({
      viewport: devices[device],
      colorScheme: theme,
      isMobile: device === "mobile",
      hasTouch: device === "mobile",
      deviceScaleFactor: 2,
      serviceWorkers: "block",
      acceptDownloads: false,
    });
    page.setDefaultTimeout(15000);
    page.on("pageerror", () =>
      abort.abort(new Error("目标页面发生脚本异常，录制已中止")),
    );
    page.on("close", cancel);
    page.on("crash", cancel);
    const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(600000)]);
    await task({ page, signal, temp, cancel });
    signal.throwIfAborted();
  } finally {
    try {
      await browser?.close();
    } finally {
      process.off("SIGINT", cancel);
      process.off("SIGTERM", cancel);
      await rm(temp, { recursive: true, force: true });
      await rmdir(frameRoot).catch((error) => {
        if (!["ENOTEMPTY", "ENOENT"].includes(error.code)) throw error;
      });
    }
  }
}
async function confirmStart(signal, cancel) {
  const terminal = createInterface({
    input: process.stdin,
    output: process.stdout,
  });
  try {
    terminal.on("SIGINT", cancel);
    const answer = await terminal.question(
      "请在隔离测试环境登录、确认脱敏、授权与主题，然后输入核验过的平台版本开始录制：",
      { signal },
    );
    if (answer.trim() !== catalog.version) throw new Error("平台版本不匹配");
  } finally {
    terminal.close();
  }
}
async function checkPage(page, config) {
  const current = new URL(page.url());
  if (
    current.origin !== config.base.origin ||
    !config.scene.steps.some((step) => {
      const path = new URL(step.path, config.base).pathname;
      return (
        current.pathname === path || current.pathname.startsWith(path + "/")
      );
    })
  )
    throw new Error("当前页面不在该场景的录制范围内");
  if (
    !(await page.evaluate(
      (theme) =>
        document.documentElement.dataset.theme === theme &&
        !document.querySelector('input[type="password"]') &&
        !document.hidden,
      config.theme,
    ))
  )
    throw new Error("请检查页面主题、登录状态与前台可见性");
}
/** 使用同一批真实 PNG 帧，按相邻采样时间编码。结尾复用原始首帧，循环边界没有像素差异。
 * 输入仅限本会话生成的顺序文件，不接受任意路径或命令行选项。
 */
export async function encodeFrames({ frames, end, temp, name, signal }) {
  if (
    !/^[a-z]+-(desktop|mobile)-(dark|light)$/.test(name) ||
    frames.length < 2 ||
    frames.length > fps * 120 + 1
  )
    throw new Error("实录名称或帧数不合法");
  const args = ["-loop", "0", "-lossless", "-m", "2"];
  for (const [index, frame] of frames.entries()) {
    const duration =
      Math.round(frames[index + 1]?.time ?? end) - Math.round(frame.time);
    if (
      !Number.isSafeInteger(duration) ||
      duration < 1 ||
      frame.file !== "frame-" + index + ".png"
    )
      throw new Error("实录帧路径或采样间隔不合法");
    args.push("-d", String(Math.min(duration, maxHoldMs)), frame.file);
  }
  const output = join("review", name);
  const execution = { cwd: temp, timeout: 240000, signal };
  args.push(
    "-d",
    String(Math.round(2000 / fps)),
    frames[0].file,
    "-o",
    output + "-loop.webp",
  );
  await run("img2webp", args, execution);
  await run(
    "cwebp",
    ["-quiet", "-lossless", frames[0].file, "-o", output + ".webp"],
    execution,
  );
}

/** 只取真实可见帧，按采样间隔无损编码。交互模式由操作者登录。自动模式须预先登录，
 * guide 仅在开始取帧后驱动页面，并在后续步骤调用 mark，超时或操作失败时不输出文件。
 */
export async function capture({ page, signal, temp, cancel }, config, guide) {
  const ready = await page.request.get(
    new URL("health/ready", config.base).href,
    { maxRedirects: 0 },
  );
  if (!ready.ok() || ready.headers()["x-platform-version"] !== catalog.version)
    throw new Error("请检查本机平台就绪状态和版本");
  // 只观察来源，不改写请求、响应或 SSE。专用浏览器随本次会话关闭。
  page.context().on("request", (request) => {
    if (new URL(request.url()).origin !== config.base.origin) cancel();
  });
  if (!guide) {
    const response = await page.goto(
      new URL(config.scene.steps[0].path, config.base).href,
      { waitUntil: "domcontentloaded" },
    );
    if (!response?.ok()) throw new Error("未能打开真实平台入口");
    signal.throwIfAborted();
    await confirmStart(signal, cancel);
  }
  await checkPage(page, config);
  await page.waitForFunction(() =>
    Array.from(document.images).every(
      (image) =>
        image.loading === "lazy" || (image.complete && image.naturalWidth > 0),
    ),
  );
  await page.evaluate(() => document.fonts.ready);
  const frames = [];
  const begin = performance.now();
  const deadline = begin + config.seconds * 1000;
  let steps = 1;
  let finished = false;
  const mark = () => {
    steps += 1;
  };
  const actions = guide?.(mark).then(
    () => {
      finished = true;
    },
    (error) => {
      cancel();
      throw error;
    },
  );
  const sample = async () => {
    let previous;
    while (!finished && performance.now() < deadline) {
      signal.throwIfAborted();
      await checkPage(page, config);
      const file = "frame-" + frames.length + ".png";
      const time = performance.now();
      const pixels = await page.screenshot({
        path: join(temp, file),
        type: "png",
        timeout: 5000,
      });
      await checkPage(page, config);
      if (!previous?.equals(pixels)) {
        frames.push({ time, file });
        previous = pixels;
      } else {
        await rm(join(temp, file));
      }
      await delay(
        Math.max(0, 1000 / fps - (performance.now() - time)),
        undefined,
        { signal },
      );
    }
    if (guide && !finished) throw new Error("场景录制超过时限");
  };
  await Promise.all([sample(), actions]);
  const end = performance.now();
  if (frames.length < 2 || (guide && steps !== config.scene.steps.length))
    throw new Error("有效帧或操作步骤不足");
  const name = [config.scene.id, config.device, config.theme].join("-");
  const output = join(temp, "review");
  await mkdir(output, { mode: 0o700 });
  await encodeFrames({ frames, end, temp, name, signal });
  signal.throwIfAborted();
  await mkdir(pending, { recursive: true, mode: 0o700 });
  const destination = join(pending, name + "-" + Date.now());
  await rename(output, destination);
  console.log("待审核动图和首帧位于", destination);
}
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const config = options(process.argv.slice(2));
  if (!process.stdin.isTTY)
    throw new Error("请在交互终端中核验真实测试服务后录制");
  await withSession(config, (session) => capture(session, config));
}
