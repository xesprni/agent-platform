/** 下一轮输入契约来自明确修订；未读取、未发布与旧会话缺绑定均不猜测可执行配置。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { useRequest } from "../../hooks/useRequest";
import { threadSchema } from "./types";

const profilePointerSchema = z.object({
  active_revision: z.number().int().positive().nullable(),
});
const inputRevisionSchema = z.object({
  revision: z.number().int().positive(),
  published: z.boolean(),
  config: z.object({
    prompt: z.object({ input_mode: z.enum(["text", "json"]) }),
    memory: z.object({ enabled: z.boolean() }),
  }),
});
export interface ConversationTarget {
  revision: number;
  inputMode: "text" | "json";
  memoryEnabled: boolean;
}
interface ConversationTargetOptions {
  scopeKey: string;
  profileId: string;
  revision: number;
  debug: boolean;
  publishedRevision?: number | null;
  threadId: string;
  thread?: z.infer<typeof threadSchema>;
}

export function useConversationTarget(options: ConversationTargetOptions) {
  const { scopeKey, profileId, revision, debug, threadId, thread } = options;
  const currentRevision = thread?.profile_revision;
  const published = !debug && !threadId ? options.publishedRevision : undefined;
  const hasThread = Boolean(thread);
  const targetKey = `${scopeKey}:${threadId}:${debug}:${revision}:${currentRevision}:${published}`;
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (threadId && (!hasThread || !currentRevision))
          return { key: targetKey, target: null };
        let targetRevision = debug ? revision : (currentRevision ?? published);
        if (targetRevision === undefined) {
          const profile = await api.request(
            `/agents/${encodeURIComponent(profileId)}`,
            profilePointerSchema,
            { signal },
          );
          targetRevision = profile.active_revision;
        }
        if (!targetRevision)
          throw new Error("Agent 尚未发布，请先发布配置后开始正式对话。");
        const version = await api.request(
          `/agents/${encodeURIComponent(profileId)}/versions/${targetRevision}`,
          inputRevisionSchema,
          { signal },
        );
        if (version.revision !== targetRevision)
          throw new Error("配置修订与请求不一致，请重新读取。");
        if (!debug && !version.published)
          throw new Error(
            "该会话使用未发布调试配置，请切换调试或显式采用已发布配置。",
          );
        return {
          key: targetKey,
          target: {
            revision: version.revision,
            inputMode: version.config.prompt.input_mode,
            memoryEnabled: version.config.memory.enabled,
          } satisfies ConversationTarget,
        };
      },
      [
        targetKey,
        profileId,
        revision,
        debug,
        threadId,
        hasThread,
        currentRevision,
        published,
      ],
    ),
  );
  return {
    ...query,
    target:
      !query.loading && !query.error && query.data?.key === targetKey
        ? query.data.target
        : null,
    missingBinding: Boolean(thread && !currentRevision),
  };
}
