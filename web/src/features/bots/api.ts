/** 用户只提供业务输入。服务端响应按生成契约约束，并在网络边界校验。 */
import { z } from "zod";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";

type Schemas = components["schemas"];
export type Bot = Required<Schemas["ProfileView"]>;
export type Draft = Required<Schemas["BotInput"]>;
export type Item = Schemas["ItemView"];
export type Memory = Required<Schemas["MemoryView"]>;
export type Note = Required<Schemas["MemoryInput"]>;
export type History = Schemas["History"];
export type Card = Schemas["Card"];
const id = z.object({ uid: z.string() });
const named = id.extend({ name: z.string() });
const agent = named.extend({ revision: z.number() });
const profile = agent.extend({
  agent_uid: z.string(),
  agent_revision: z.number(),
  needs: z.number(),
  restricted: z.boolean(),
  avatar: z.string(),
  color: z.enum(["info", "warning", "primary", "success"]),
  enabled: z.boolean(),
  partners: z.array(z.string()),
  external: z.boolean(),
  applications: z.array(z.string()),
  description: z.string(),
  soul_prompt: z.string(),
});
const team = z.object({
  bots: z.array(profile),
  bots_truncated: z.boolean().optional(),
  agents_truncated: z.boolean().optional(),
  applications_truncated: z.boolean().optional(),
  agents: z.array(agent),
  applications: z.array(named),
  admin: z.boolean(),
}) satisfies z.ZodType<Schemas["Team"]>;
const workspace = z.object({
  chats_truncated: z.boolean().optional(),
  items_truncated: z.boolean().optional(),
  memories_truncated: z.boolean().optional(),
  remotes_truncated: z.boolean().optional(),
  chats: z.array(
    id.extend({
      home: z.boolean(),
      title: z.string(),
      thread_uid: z.string().nullable(),
    }),
  ),
  memories: z.array(
    id.extend({
      active: z.boolean(),
      source: z.string(),
      content: z.string(),
      topic: z.string(),
      revision: z.number(),
      created_at: z.string(),
    }),
  ),
  items: z.array(
    id.extend({
      chat_uid: z.string(),
      title: z.string(),
      done_means: z.string(),
      state: z.enum([
        "planned",
        "in_progress",
        "waiting",
        "needs_you",
        "done",
        "canceled",
      ]),
      context: z.string(),
      question: z.string(),
      choices: z.array(z.string()),
      events: z.array(z.string()),
      events_truncated: z.boolean().optional(),
      revision: z.number(),
    }),
  ),
  remotes: z.array(named),
}) satisfies z.ZodType<Schemas["Workspace"]>;
const history = z.object({
  chat: id.extend({
    home: z.boolean(),
    title: z.string(),
    thread_uid: z.string().nullable(),
  }),
  turns_truncated: z.boolean().optional(),
  messages_truncated: z.boolean().optional(),
  turns: z.array(
    id.extend({
      content: z.string(),
      status: z.string(),
      output: z.string(),
      thread_uid: z.string(),
      agent_uid: z.string(),
      attempt: z.number(),
      created_at: z.string(),
    }),
  ),
  messages: z.array(
    id.extend({
      source: z.string(),
      target: z.string(),
      kind: z.enum(["handoff", "reply", "question"]),
      pending: z.boolean(),
      content: z.string(),
      hop_depth: z.number(),
      correlation_id: z.string(),
    }),
  ),
}) satisfies z.ZodType<History>;
const card = z.object({
  name: z.string(),
  description: z.string(),
  url: z.string(),
  version: z.string(),
  capabilities: z.record(z.string(), z.boolean()),
  authentication: z.record(z.string(), z.array(z.string())),
  skills: z.array(
    z.record(z.string(), z.union([z.string(), z.array(z.string())])),
  ),
  defaultInputModes: z.array(z.string()),
  defaultOutputModes: z.array(z.string()),
}) satisfies z.ZodType<Card>;
export type Team = z.infer<typeof team>;
export type Workspace = z.infer<typeof workspace>;
export type Partner = { target: string; kind: "question" | "handoff" };
export class BotApi {
  static team = (signal: AbortSignal) => api.request("/bots", team, { signal });
  static workspace = (uid: string, signal: AbortSignal) =>
    api.request("/bots/" + uid, workspace, { signal });
  static history = (uid: string, chat: string, signal: AbortSignal) =>
    api.request("/bots/" + uid + "/chats/" + chat, history, { signal });
  static card = (uid: string, signal: AbortSignal) =>
    api.request("/bots/" + uid + "/agent.json", card, { signal });
  static save = (draft: Draft, uid?: string) =>
    api.request(uid ? "/bots/" + uid : "/bots", id, {
      method: uid ? "PUT" : "POST",
      body: draft,
    });
  static chat = (uid: string, body: Schemas["ChatInput"]) =>
    api.request("/bots/" + uid + "/chats", id, { method: "POST", body });
  static memory = (uid: string, body: Note, record?: string) =>
    api.request(
      "/bots/" + uid + "/memories" + (record ? "/" + record : ""),
      id,
      { method: record ? "PUT" : "POST", body },
    );
  static forget = (uid: string, memory: Memory) =>
    api.request(
      "/bots/" +
        uid +
        "/memories/" +
        memory.uid +
        "?revision=" +
        memory.revision,
      z.null(),
      { method: "DELETE" },
    );
  static change = (
    uid: string,
    item: Item,
    change: Omit<Schemas["Transition"], "revision">,
  ) =>
    api.request("/bots/" + uid + "/items/" + item.uid, id, {
      method: "POST",
      body: { ...change, revision: item.revision },
    });
  static send = (
    uid: string,
    chat: string,
    message: Schemas["Send"],
    partner?: Partner,
  ) =>
    api.request(
      "/bots/" + uid + "/chats/" + chat + (partner ? "/delegate" : "/send"),
      id,
      { method: "POST", body: { ...message, ...partner } },
    );
  static cancel = (uid: string) =>
    api.request("/agent-runs/" + uid + "/cancel", z.object({}), {
      method: "POST",
    });
  static register = (uid: string, body: Schemas["Register"]) =>
    api.request("/bots/" + uid + "/remotes", id, { method: "POST", body });
  static disable = (uid: string, remote: string) =>
    api.request("/bots/" + uid + "/remotes/" + remote, z.null(), {
      method: "DELETE",
    });
  static archive = (bot: Bot) =>
    api.request("/bots/" + bot.uid + "?revision=" + bot.revision, z.null(), {
      method: "DELETE",
    });
}
