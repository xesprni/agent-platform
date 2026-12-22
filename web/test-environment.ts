/** jsdom负责DOM；fetch、Request与取消信号保留同一Node运行时，避免跨realm校验失败。 */
import { builtinEnvironments, type Environment } from "vitest/runtime";

export default {
  name: "browser-with-native-fetch",
  viteEnvironment: "client",
  async setup(global, options) {
    const nativeAbortController = global.AbortController;
    const nativeAbortSignal = global.AbortSignal;
    const environment = await builtinEnvironments.jsdom.setup(global, options);
    global.AbortController = nativeAbortController;
    global.AbortSignal = nativeAbortSignal;
    return environment;
  },
} satisfies Environment;
