/** 部署清单仅提供中文注释。工具和计数只取本次成功的远端发现回执。 */
import { z } from "zod";
import { api, ApiRequestLimits } from "../../api/client";
import { jsonObject } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";

const toolInfo = z.object({
  name: z.string().min(1),
  category: z.string(),
  summary: z.string(),
});
const connection = z.object({
  name: z.string().min(1),
  url: z.string().min(1),
  transport: z.literal("streamable_http"),
  authentication: z.literal("Bearer"),
  timeout_seconds: z.number().int().positive(),
  tools: z.array(toolInfo),
}) satisfies z.ZodType<components["schemas"]["GrafanaConnectionInfo"]>;
const discovered = z.object({
  name: z.string().min(1),
  description: z.string(),
  inputSchema: jsonObject,
}) satisfies z.ZodType<components["schemas"]["DiscoveredMCPTool"]>;
const discovery = z.object({
  status: z.literal("SUCCEEDED"),
  checked_at: z.iso.datetime({ offset: true }),
  duration_ms: z.number().int().nonnegative(),
  tools: z.array(discovered),
}) satisfies z.ZodType<components["schemas"]["MCPDiscoveryResult"]>;

export type DefaultConnection = z.infer<typeof connection>;

/** 自定义连接兼容早期没有工具说明的目录，保留工具运行标识。 */
const customDiscovery = z.object({
  status: z.literal("SUCCEEDED"),
  tools: z.array(
    discovered.extend({
      description: z
        .string()
        .nullish()
        .transform((value) => value ?? ""),
      wire_name: z.string().optional(),
    }),
  ),
});
export type RemoteTool = z.infer<typeof customDiscovery>["tools"][number] & {
  category?: string;
  summary?: string;
};

export interface McpDiscovery {
  tools: RemoteTool[];
  /** 只有默认连接的服务端回执提供检测时间和耗时。 */
  checked_at?: string;
  duration_ms?: number;
}

class McpTestLimits {
  /** 给服务端总期限后的响应序列化和传输留出余量。 */
  static readonly responseGraceMs = 5000;
}

export const mcpApi = {
  detail: (signal: AbortSignal) =>
    api.request("/mcp-connections/default", connection, { signal }),
  testDefault: async (
    detail: DefaultConnection,
    signal: AbortSignal,
  ): Promise<McpDiscovery> => {
    const result = await api.request(
      "/mcp-connections/default/test",
      discovery,
      {
        method: "POST",
        signal,
        timeoutMs: Math.min(
          ApiRequestLimits.maxTimeoutMs,
          detail.timeout_seconds * 1000 + McpTestLimits.responseGraceMs,
        ),
      },
    );
    const labels = new Map(detail.tools.map((item) => [item.name, item]));
    return {
      ...result,
      tools: result.tools.map((tool) => {
        const label = labels.get(tool.name);
        return { ...tool, category: label?.category, summary: label?.summary };
      }),
    };
  },
  testCustom: (id: string, signal: AbortSignal): Promise<McpDiscovery> =>
    api.request(
      `/mcp-connections/${encodeURIComponent(id)}/test`,
      customDiscovery,
      {
        method: "POST",
        signal,
      },
    ),
};

export function transportName(transport?: string) {
  if (transport === "streamable_http") return "Streamable HTTP";
  if (transport === "sse") return "SSE";
  return transport ?? "未提供";
}
