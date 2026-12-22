import { expect, it } from "vitest";
import { assetSchema, resourceCommand, resourceDraft } from "./types";
import { assetVersionDetailSchema } from "./versions";

it("窗口读取保留已声明值与未知，提交不会删除逐模型窗口", () => {
  const input = {
    id: "window",
    name: "窗口",
    revision: 1,
    enabled: true,
    capabilities: { context_window: 64000 },
    model_capabilities: {
      small: { context_window: 16000 },
      unknown: { context_window: null },
    },
  };
  const parsed = assetSchema.parse(input);
  const command = resourceCommand({
    kind: "model-connections",
    draft: resourceDraft(parsed),
    asset: parsed,
  });
  expect(command).toMatchObject({
    capabilities: { context_window: 64000 },
    model_capabilities: input.model_capabilities,
  });
  expect(
    assetSchema.safeParse({ ...input, capabilities: { context_window: 999 } })
      .success,
  ).toBe(false);
});
const model = assetSchema.parse({
  id: "model-1",
  name: "模型",
  revision: 4,
  enabled: true,
  base_url: "https://example.com/v1",
  model_ids: ["model-a"],
  has_credential: true,
});
it("编辑模型时不回显秘密，空密码不会覆盖已有凭据", () => {
  const draft = resourceDraft(model);
  expect(draft.secret).toBe("");
  const command = resourceCommand({
    kind: "model-connections",
    draft,
    asset: model,
  });
  expect(command).not.toHaveProperty("credential");
  expect(command).toMatchObject({
    expected_revision: 4,
    base_url: "https://example.com/v1",
    model_ids: ["model-a"],
  });
});
it("非空新密钥只进入写入 credential，并与 CAS 一起发送", () => {
  const command = resourceCommand({
    kind: "model-connections",
    draft: { ...resourceDraft(model), secret: "test-key" },
    asset: model,
  });
  expect(command).toMatchObject({
    expected_revision: 4,
    credential: { api_key: "test-key" },
  });
});
it("历史部分能力按旧默认读取，逐模型独立补缺且不改原始版本JSON", () => {
  const config = {
    provider: "openai-compatible",
    base_url: "https://example.com/v1",
    model_ids: ["first", "second"],
    capabilities: { structured_output: true },
    model_capabilities: { second: { streaming: false } },
    extension: { preserved: true },
  };
  const original = JSON.stringify(config);
  const asset = assetSchema.parse({ ...model, ...config });
  const draft = resourceDraft(asset);
  expect(draft.capabilities).toEqual({
    streaming: true,
    structured_output: true,
    temperature: true,
    top_p: true,
  });
  expect(draft.model_capabilities.second).toEqual({
    streaming: false,
    structured_output: false,
    temperature: true,
    top_p: true,
  });
  const history = assetVersionDetailSchema.parse({
    asset_id: model.id,
    revision: 1,
    digest: "original-fixed-digest",
    created_at: "2026-10-27T00:00:00Z",
    config,
  });
  expect(history.config).toEqual(config);
  expect(history.digest).toBe("original-fixed-digest");
  expect(JSON.stringify(config)).toBe(original);
  expect(history.config.capabilities).toEqual({ structured_output: true });
  expect(history.config.model_capabilities).toEqual({
    second: { streaming: false },
  });
});
it("新建采用全关闭，已有资产缺组按旧读，显式关闭不被读取默认覆盖", () => {
  const disabled = {
    streaming: false,
    structured_output: false,
    temperature: false,
    top_p: false,
  };
  expect(resourceDraft().capabilities).toEqual(disabled);
  expect(resourceDraft(model).capabilities).toEqual({
    streaming: true,
    structured_output: false,
    temperature: true,
    top_p: true,
  });
  const explicit = assetSchema.parse({
    ...model,
    capabilities: disabled,
    model_capabilities: { "model-a": disabled },
  });
  expect(resourceDraft(explicit).capabilities).toEqual(disabled);
  expect(resourceDraft(explicit).model_capabilities["model-a"]).toEqual(
    disabled,
  );
});
it("MCP 清空白名单与停用为显式值，不作为缺省忽略", () => {
  const command = resourceCommand({
    kind: "mcp-connections",
    draft: { ...resourceDraft(model), enabled: false, identifiers: "" },
    asset: model,
  });
  expect(command).toMatchObject({
    enabled: false,
    allowed_tools: [],
    expected_revision: 4,
  });
  expect(command).not.toHaveProperty("credential");
});
it("Skill 更新包含元信息与修订，创建不发送编辑专用字段", () => {
  const draft = {
    ...resourceDraft(),
    name: "规则技能",
    skillPackage: {
      content: "# 指令",
      files: [{ path: "references/字段.md", content: "# 字段说明" }],
    },
    description: "说明",
  };
  expect(resourceCommand({ kind: "skills", draft })).toEqual({
    name: "规则技能",
    content: "# 指令",
    files: [{ path: "references/字段.md", content: "# 字段说明" }],
    description: "说明",
  });
  const skill = assetSchema.parse({
    id: "skill-1",
    name: "原技能",
    revision: 3,
    enabled: true,
    content: "原正文",
    files: [],
  });
  expect(
    resourceCommand({
      kind: "skills",
      draft: { ...draft, enabled: false },
      asset: skill,
    }),
  ).toEqual({
    name: "规则技能",
    content: "# 指令",
    files: [{ path: "references/字段.md", content: "# 字段说明" }],
    description: "说明",
    expected_revision: 3,
    enabled: false,
  });
});
