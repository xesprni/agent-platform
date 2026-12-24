/** 只在本机提供构建产物，固定子路径便于发现误用的根绝对路径。 */
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";
const mime = {
  ".ico": "image/x-icon",
  ".js": "text/javascript",
  ".html": "text/html; charset=utf-8",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".webp": "image/webp",
};
const prefix = "/jianhao/";
export async function preview(port = 0) {
  const root = resolve("dist");
  const server = createServer(async (req, res) => {
    // 独立查看图片时 Chrome 自动请求域名根图标，即使网站挂在子目录。
    const requested = new URL(req.url, "http://127.0.0.1").pathname;
    const pathname =
      requested === "/favicon.ico" ? prefix + "favicon.ico" : requested;
    const file = resolve(root, pathname.slice(prefix.length) || "index.html");
    try {
      if (
        pathname.startsWith(prefix) &&
        file.startsWith(root + sep) &&
        mime[extname(file)]
      ) {
        const body = await readFile(file);
        res.writeHead(200, { "Content-Type": mime[extname(file)] });
        res.end(body);
        return;
      }
    } catch {}
    res.writeHead(404);
    res.end();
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
  const { url } = await preview(Number(process.env.PORT ?? 4173));
  console.log(url);
}
