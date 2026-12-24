/** 子路径静态预览只监听本机，支持录屏按字节读取。所有响应均禁止嗅探内容类型。 */
import { createServer } from "node:http";
import { createReadStream } from "node:fs";
import { realpath, stat } from "node:fs/promises";
import { pipeline } from "node:stream/promises";
import { extname, resolve, sep } from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const mime = {
  ".ico": "image/x-icon",
  ".js": "text/javascript",
  ".html": "text/html; charset=utf-8",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".webp": "image/webp",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
};
const prefix = "/jianhao/";
const directory = fileURLToPath(new URL("../dist", import.meta.url));
/** 程序调用允许传入零以选择临时端口，环境变量只接受 1 至 65535 的十进制整数。 */
export function parsePort(value) {
  if (!/^[1-9]\d{0,4}$/.test(value) || Number(value) > 65535)
    throw new RangeError("PORT 应为 1 至 65535 的整数");
  return Number(value);
}
/** 解析浏览器媒体请求的单一字节区间，越界或多段请求返回空值。 */
export function rangeOf(header, size) {
  if (!header) return { start: 0, end: size - 1 };
  const parts = /^bytes=(\d*)-(\d*)$/.exec(header);
  if (!parts || (!parts[1] && !parts[2])) return null;
  const start = parts[1]
    ? Number(parts[1])
    : Math.max(0, size - Number(parts[2]));
  const end =
    parts[1] && parts[2] ? Math.min(size - 1, Number(parts[2])) : size - 1;
  return start <= end ? { start, end } : null;
}
async function serve(root, req, res) {
  res.setHeader("X-Content-Type-Options", "nosniff");
  const respond = (code) => {
    res.writeHead(code);
    res.end();
  };
  if (!["GET", "HEAD"].includes(req.method)) {
    res.setHeader("Allow", "GET, HEAD");
    return respond(405);
  }
  let url;
  try {
    url = new URL(req.url, "http://127.0.0.1");
    if (!req.url.startsWith("/") || url.origin !== "http://127.0.0.1")
      return respond(400);
  } catch {
    return respond(400);
  }
  if (url.pathname === prefix.slice(0, -1)) {
    res.setHeader("Location", prefix + url.search);
    return respond(308);
  }
  // 单独查看媒体时 Chrome 自动请求域名根图标。
  const path =
    url.pathname === "/favicon.ico" ? prefix + "favicon.ico" : url.pathname;
  if (!path.startsWith(prefix)) return respond(404);
  const candidate = resolve(root, path.slice(prefix.length) || "index.html");
  const type = mime[extname(candidate)];
  if (!type || !candidate.startsWith(root + sep)) return respond(404);
  try {
    const file = await realpath(candidate);
    if (!file.startsWith(root + sep)) return respond(404);
    const info = await stat(file);
    if (!info.isFile()) return respond(404);
    const range = rangeOf(req.headers.range, info.size);
    if (!range) {
      res.setHeader("Content-Range", "bytes */" + info.size);
      return respond(416);
    }
    const { start, end } = range;
    res.setHeader("Accept-Ranges", "bytes");
    res.setHeader("Content-Type", type);
    res.setHeader("Content-Length", end - start + 1);
    if (req.headers.range)
      res.setHeader("Content-Range", `bytes ${start}-${end}/${info.size}`);
    res.writeHead(req.headers.range ? 206 : 200);
    if (req.method === "HEAD" || info.size === 0) return res.end();
    await pipeline(createReadStream(file, { start, end }), res);
  } catch {
    if (res.headersSent) res.destroy();
    else respond(404);
  }
}
export async function preview(port = 0) {
  if (port !== 0) parsePort(String(port));
  const root = await realpath(directory);
  const server = createServer((req, res) => {
    void serve(root, req, res).catch(() => res.destroy());
  });
  await new Promise((ready, reject) => {
    server.on("error", reject);
    server.listen(port, "127.0.0.1", ready);
  });
  return { url: `http://127.0.0.1:${server.address().port}${prefix}`, server };
}
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const { url } = await preview(parsePort(process.env.PORT ?? "4173"));
  console.log(url);
}
