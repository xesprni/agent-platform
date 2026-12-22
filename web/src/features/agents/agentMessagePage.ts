/** 游标消息页绑定生成协议；旧偏移接口的可空历史消息契约保持独立。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { messageSchema } from "./types";

const messagePageItemSchema = messageSchema.extend({
  run_id: z.string(),
  created_at: z.string(),
}) satisfies z.ZodType<components["schemas"]["AgentMessageView"]>;
export type ConversationMessage = z.infer<typeof messagePageItemSchema>;
const replyPreviewSchema = z.object({
  content: z.string(),
  truncated: z.boolean(),
}) satisfies z.ZodType<components["schemas"]["AgentReplyPreview"]>;
export type ReplyPreview = z.infer<typeof replyPreviewSchema>;
export type ReplyPreviews = Record<string, ReplyPreview>;
export const agentMessagePageSchema = z
  .object({
    items: z.array(messagePageItemSchema),
    total: z.number().int().nonnegative(),
    has_more: z.boolean(),
    before_cursor: z.string().nullable(),
    reply_previews: z.record(z.string(), replyPreviewSchema).optional(),
  })
  .superRefine((page, context) => {
    if (
      page.before_cursor !== null &&
      (!page.has_more || page.before_cursor !== page.items[0]?.id)
    )
      context.addIssue({
        code: "custom",
        message: "消息历史游标与当前页不一致",
      });
  }) satisfies z.ZodType<components["schemas"]["AgentMessagePage"]>;
export type AgentMessagePage = z.infer<typeof agentMessagePageSchema>;
