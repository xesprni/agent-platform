import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import tailwindcss from "@tailwindcss/vite";
import { consoleBuildMetaName } from "./src/app/buildIdentity";

const persistenceSqlPath = fileURLToPath(
  new URL("../sql/initialize_agent_persistence.sql", import.meta.url),
);

/** 指纹覆盖入口、静态图标及全部打包资源，同一份分发产物在各副本上得到相同标识。 */
const consoleBuildIdentity: Plugin = {
  name: "console-build-identity",
  apply: "build",
  transformIndexHtml: {
    order: "post",
    async handler(html, { bundle }) {
      if (!bundle) return;
      const digest = createHash("sha256").update(html);
      // public 中的图标由 Vite 原样复制，不属于 Rollup 的输出清单。
      digest.update(
        await readFile(new URL("./public/favicon.svg", import.meta.url)),
      );
      for (const name of Object.keys(bundle).sort()) {
        const output = bundle[name];
        const content = output.type === "chunk" ? output.code : output.source;
        digest
          .update(name)
          .update("\0")
          .update(createHash("sha256").update(content).digest());
      }
      return [
        {
          tag: "meta",
          attrs: { name: consoleBuildMetaName, content: digest.digest("hex") },
        },
      ];
    },
  },
};

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    tailwindcss(),
    consoleBuildIdentity,
  ],
  resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
  server: {
    // Vite 检查实际文件与带查询的模块标识；两者都限定在同一份 DBA 脚本。
    fs: {
      allow: [
        fileURLToPath(new URL("./", import.meta.url)),
        persistenceSqlPath,
        `${persistenceSqlPath}?url&no-inline`,
      ],
    },
    proxy: Object.fromEntries(
      ["/admin/riskcenter", "/api/riskcenter", "/rpc-api/riskcenter"].map(
        (prefix) => [
          prefix,
          {
            target:
              loadEnv(mode, ".", "VITE_").VITE_API_TARGET ||
              "http://127.0.0.1:8080",
            ws: prefix === "/rpc-api/riskcenter",
          },
        ],
      ),
    ),
    headers: {
      "Cross-Origin-Opener-Policy": "same-origin",
      "Cross-Origin-Embedder-Policy": "require-corp",
    },
  },
  build: {
    target: "es2022",
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("/node_modules/")) return;
          if (/\/node_modules\/(react|react-dom|scheduler)\//.test(id)) return "vendor-react";
          if (id.includes("/node_modules/zod/")) return "vendor-zod";
          if (/\/node_modules\/(react-markdown|remark-gfm)\//.test(id)) return "vendor-markdown";
        },
      },
    },
  },
  test: {
    environment: "./test-environment.ts",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
}));
