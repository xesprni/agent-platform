/** 仅保护位于 macOS 独立挂载卷上的开发服务。构建和生产静态站点不加载本模块。 */
import { copyFileSync, mkdtempSync, rmSync, statSync } from "node:fs";
import { stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

class DevWorkspaceDefaults {
  static checkIntervalMs = 15_000;
  static tempPrefix = "agent-platform-dev-";
}

/**
 * 只复制当前 Vite 实际依赖的原生程序。工作卷被强制卸载时，已映射的可执行文件
 * 也会失效，此时即使关闭父进程，子进程也未必能正常处理管道关闭。
 * @param {() => string} resolveEsbuild 按需解析当前平台二进制的绝对路径。
 */
function prepareEsbuild(resolveEsbuild) {
  if (process.env.ESBUILD_BINARY_PATH) return;
  const binary = resolveEsbuild();
  if (statSync(binary).dev === statSync(tmpdir()).dev) return;

  const directory = mkdtempSync(
    join(tmpdir(), DevWorkspaceDefaults.tempPrefix),
  );
  process.once("exit", () =>
    rmSync(directory, { recursive: true, force: true }),
  );
  const copy = join(directory, "esbuild");
  copyFileSync(binary, copy);
  process.env.ESBUILD_BINARY_PATH = copy;
}

/**
 * 区分仍在使用的工作目录和后来挂载到同一路径的新目录，避免旧服务继续占用端口。
 * 仅供开发进程启动时调用一次。目录失效时以非零状态退出，正常退出时删除本次副本。
 * @param {() => string} resolveEsbuild 当前 Vite 依赖的原生程序路径解析器。
 */
export function guardDevWorkspace(resolveEsbuild) {
  const root = process.cwd();
  const original = statSync(root);
  if (original.dev === statSync(tmpdir()).dev) return;
  prepareEsbuild(resolveEsbuild);

  /** @param {string} path 待核对的工作目录路径。 */
  const matchesRoot = async (path) => {
    const current = await stat(path);
    return current.dev === original.dev && current.ino === original.ino;
  };
  async function check() {
    // 重新挂载可能复用设备号和目录号，必须同时核对进程持有的旧目录与绝对路径。
    try {
      if ((await matchesRoot(".")) && (await matchesRoot(root))) {
        schedule();
        return;
      }
    } catch {
      // 目录已随工作卷卸载，旧的文件监听和模块缓存都不能复用。
    }
    console.error("开发工作目录已失效，请确认挂载后重新启动 pnpm dev。");
    process.exit(1);
  }
  // 等待上次检查完成，避免卷响应慢时阻塞 Vite 或积压检查。计时器不延长 CLI 生命周期。
  function schedule() {
    setTimeout(check, DevWorkspaceDefaults.checkIntervalMs).unref();
  }
  schedule();
}
