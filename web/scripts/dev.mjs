/** 本地开发入口。保留 Vite CLI 的参数、信号和热更新，不引入额外的常驻进程。 */
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { guardDevWorkspace } from "./dev-workspace.mjs";

const require = createRequire(import.meta.url);
const vitePackage = require.resolve("vite/package.json");
const cli = join(dirname(vitePackage), require(vitePackage).bin.vite);

/** 从 Vite 的依赖链定位对应架构的程序，避免与其他工具安装的版本混用。 */
function resolveMacEsbuild() {
  const esbuild = createRequire(vitePackage).resolve("esbuild/package.json");
  return createRequire(esbuild).resolve(
    `@esbuild/darwin-${process.arch}/bin/esbuild`,
  );
}

// 加载 Vite 配置本身就会启动 esbuild，必须在导入 CLI 之前准备好可执行文件。
if (process.platform === "darwin") guardDevWorkspace(resolveMacEsbuild);
process.argv[1] = cli;
await import(pathToFileURL(cli).href);
