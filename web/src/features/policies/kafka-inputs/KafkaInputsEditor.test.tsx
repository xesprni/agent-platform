/** 通过真实表单控件验证 Schema 来源选择、映射草稿和服务端预览边界。 */
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { ChangeEditor } from "../ChangeEditor";
import { policyApi } from "../api";
import { Button, Drawer } from "../../../components/ui";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import {
  bundleSchema,
  type PolicyBundle,
  type Change,
} from "../../../api/contracts";
import type {
  KafkaInputEntry,
  KafkaInputSource,
} from "../../../api/kafkaInputContracts";
import { chooseSelect, readSelectedValue } from "../../../test-support/select";
import { PolicyDraftInputs } from "../PolicyDraftInputs";
import { KafkaInputsEditor } from "./KafkaInputsEditor";

// 隔离第三方画布渲染，保留真实抽屉、消息编辑器与候选保存协调。
vi.mock("../../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
vi.mock("../PolicyCanvas", () => ({
  default: function TestCanvas({
    changeId,
    bundle,
    disabled,
    onChange,
  }: {
    changeId: string;
    bundle: PolicyBundle;
    disabled: boolean;
    onChange: (value: PolicyBundle) => void;
  }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <Button onClick={() => setOpen(true)}>Kafka 消息输入</Button>
        <Drawer
          open={open}
          title="Kafka 消息输入"
          keepMounted
          contextKey={changeId}
          onClose={() => setOpen(false)}
        >
          <KafkaInputsEditor
            changeId={changeId}
            bundle={bundle}
            disabled={disabled}
            onChange={onChange}
            active={open}
          />
        </Drawer>
      </>
    );
  },
}));

const sourceSchema = {
  type: "object",
  properties: {
    eventId: { type: "string" },
    userId: { type: "string" },
    time: { type: "string", format: "date-time" },
    order: {
      type: "object",
      properties: {
        id: { type: "string" },
        amount: { type: "number", minimum: 0 },
      },
    },
  },
};
const mapping: KafkaInputEntry = {
  trigger_id: "trigger-one",
  source_revision: 1,
  source_schema: sourceSchema,
  source_schema_digest: "digest-one",
  request: {
    request_id: "/eventId",
    business_id: "/order/id",
    subject_id: "/userId",
    event_time: "/time",
  },
  data: { amount: "/order/amount" },
};
const source: KafkaInputSource = {
  change_id: "change-one",
  revision: 1,
  trigger_id: "trigger-one",
  source_revision: 1,
  name: "订单消息",
  topic: "orders",
  enabled: false,
  message_schema: sourceSchema,
  schema_digest: "digest-one",
  fields: [
    {
      pointer: "",
      label: "整个消息正文",
      types: ["object"],
      required: true,
      description: null,
    },
    ...[
      ["/eventId", "eventId", "string"],
      ["/userId", "userId", "string"],
      ["/time", "time", "string"],
      ["/order", "order", "object"],
      ["/order/id", "order.id", "string"],
      ["/order/amount", "order.amount", "number"],
    ].map(([pointer, label, type]) => ({
      pointer,
      label,
      types: [type],
      required: true,
      description: null,
    })),
  ],
};
const initial = bundleSchema.parse({
  schema_version: 2,
  graph: { nodes: [{ id: "input", kind: "context" }], edges: [] },
  rules: {},
  operations: {},
  connections: {},
  kafka_inputs: { schema_version: 1, entries: [mapping] },
});
let latest: PolicyBundle;
let currentRevision: number;
let posts: { body: Record<string, unknown>; signal?: AbortSignal | null }[];
let previewResponse: (request: {
  body: Record<string, unknown>;
  signal?: AbortSignal | null;
}) => Promise<Response>;
function preview() {
  return Response.json({
    execution_status: "NOT_RUN",
    valid: true,
    request: { request_id: "E001", data: { amount: 1000 } },
    inputs: { amount: 1000 },
    diagnostics: [],
  });
}
beforeEach(() => {
  latest = initial;
  currentRevision = 1;
  posts = [];
  previewResponse = async () => preview();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("kafka-input-preview")) {
        const request = {
          body: JSON.parse(String(init?.body)),
          signal: init?.signal,
        };
        posts.push(request);
        return previewResponse(request);
      }
      if (url.includes("kafka-input-sources?"))
        return Response.json({
          change_id: "change-one",
          revision: 1,
          items: [
            {
              trigger_id: "trigger-one",
              name: "订单消息",
              topic: "orders",
              revision: currentRevision,
              enabled: false,
              has_schema: true,
              schema_digest:
                currentRevision === 1 ? "digest-one" : "digest-two",
            },
          ],
          total: 1,
        });
      if (url.includes("kafka-input-sources/trigger-one?revision=1"))
        return Response.json(source);
      if (url.includes("kafka-input-sources/trigger-one?revision=2"))
        return Response.json({
          ...source,
          source_revision: 2,
          schema_digest: "digest-two",
          message_schema: { ...sourceSchema, description: "新版消息" },
        });
      throw new Error(`未预期请求 ${url}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function Harness({
  bundle = initial,
  disabled = false,
}: {
  bundle?: PolicyBundle;
  disabled?: boolean;
}) {
  const [current, setCurrent] = useState(bundle);
  return (
    <PolicyDraftInputs>
      <KafkaInputsEditor
        changeId="change-one"
        bundle={current}
        disabled={disabled}
        active
        onChange={(value) => {
          latest = value;
          setCurrent(value);
        }}
      />
    </PolicyDraftInputs>
  );
}
async function applySample(
  sample = '{"eventId":"E001","userId":"U001","time":"2026-11-02T10:00:00+08:00","order":{"id":"O001","amount":1000}}',
) {
  fireEvent.change(screen.getByRole("textbox", { name: "Kafka 消息示例" }), {
    target: { value: sample },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
}
it("从固定 Schema 选择嵌套字段，并显式选择整个正文而不是默认复制", async () => {
  render(<Harness />);
  await screen.findByRole("heading", { name: "订单消息" });
  expect(readSelectedValue("业务字段 amount")).toBe("/order/amount");
  fireEvent.change(screen.getByLabelText("新业务字段名"), {
    target: { value: "payload" },
  });
  expect(screen.getByRole("button", { name: "添加业务字段" })).toBeDisabled();
  await chooseSelect("新业务字段来源", "整个消息正文 · object · 必填");
  fireEvent.click(screen.getByRole("button", { name: "添加业务字段" }));
  expect(latest.kafka_inputs?.entries[0].data).toEqual({
    amount: "/order/amount",
    payload: "",
  });
  expect(posts).toHaveLength(0);
});
it("预览提交未保存映射和样例，服务端返回规范化请求且不修改 bundle", async () => {
  render(<Harness />);
  await screen.findByRole("heading", { name: "订单消息" });
  await applySample();
  await screen.findByText("输入校验通过 · 尚未执行策略");
  expect(posts).toHaveLength(1);
  expect(posts[0].body).toMatchObject({
    mapping,
    sample: { order: { amount: 1000 } },
    input_schema: {},
  });
  expect(latest).toEqual(initial);
  fireEvent.change(screen.getByRole("textbox", { name: "Kafka 消息示例" }), {
    target: { value: "{bad json" },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("textbox", { name: "Kafka 消息示例" })).toHaveValue(
    "{bad json",
  );
  expect(posts).toHaveLength(1);
  expect(
    screen.queryByText("输入校验通过 · 尚未执行策略"),
  ).not.toBeInTheDocument();
});
it("修改映射取消旧预览，迟到响应不能覆盖新诊断", async () => {
  let completeOld: ((response: Response) => void) | undefined;
  previewResponse = () =>
    new Promise<Response>((resolve) => {
      completeOld = resolve;
    });
  render(<Harness />);
  await screen.findByRole("heading", { name: "订单消息" });
  await applySample();
  await waitFor(() => expect(posts).toHaveLength(1));
  previewResponse = async () =>
    Response.json({
      execution_status: "NOT_RUN",
      valid: false,
      request: null,
      inputs: null,
      diagnostics: [
        {
          code: "KAFKA_MAPPING_PATH_MISSING",
          source_pointer: "/missing",
          target_field: "amount",
          schema_path: null,
        },
      ],
    });
  fireEvent.change(screen.getByLabelText("业务字段 amount 精确路径"), {
    target: { value: "/missing" },
  });
  await screen.findByText(/KAFKA_MAPPING_PATH_MISSING/);
  expect(posts[0].signal?.aborted).toBe(true);
  completeOld?.(preview());
  await waitFor(() =>
    expect(
      screen.queryByText("输入校验通过 · 尚未执行策略"),
    ).not.toBeInTheDocument(),
  );
});
it("策略输入类型冲突不覆盖已有约束，只读配置不可修改", async () => {
  const conflicting = {
    ...initial,
    input_schema: {
      type: "object",
      properties: { amount: { type: "string" } },
    },
  };
  render(<Harness bundle={conflicting} />);
  await screen.findByRole("heading", { name: "订单消息" });
  fireEvent.click(
    screen.getByRole("button", { name: "策略输入类型与固定来源" }),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "将映射类型合并到策略输入 Schema" }),
  );
  await screen.findByText(/已有不同类型/);
  expect(latest).toEqual(initial);
  cleanup();
  render(<Harness disabled />);
  await screen.findByRole("heading", { name: "订单消息" });
  expect(
    screen.getByRole("combobox", { name: "业务字段 amount" }),
  ).toBeDisabled();
  expect(screen.getByRole("button", { name: "移除此映射" })).toBeDisabled();
});
it("无映射时从本策略停用触发器添加来源，保存固定 Schema 与修订", async () => {
  const empty = { ...initial };
  delete empty.kafka_inputs;
  render(<Harness bundle={empty} />);
  await chooseSelect("添加触发器来源", "订单消息 · orders · 已停用");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "添加映射" })).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "添加映射" }));
  expect(latest.kafka_inputs?.entries[0]).toMatchObject({
    trigger_id: "trigger-one",
    source_revision: 1,
    source_schema_digest: "digest-one",
    source_schema: sourceSchema,
    request: { request_id: "" },
  });
});

it("来源 Schema 更新只提示，显式采用前保持原修订与原有字段映射", async () => {
  currentRevision = 2;
  render(<Harness />);
  await screen.findByRole("heading", { name: "订单消息" });
  expect(latest.kafka_inputs?.entries[0].source_revision).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "查看最新 Schema" }));
  await screen.findByRole("button", { name: "待采用来源 r2 Schema" });
  expect(
    screen.getByRole("combobox", { name: "业务字段 amount" }),
  ).toBeDisabled();
  fireEvent.click(
    screen.getByRole("button", { name: "采用此 Schema，保留字段映射" }),
  );
  expect(latest.kafka_inputs?.entries[0]).toMatchObject({
    source_revision: 2,
    source_schema_digest: "digest-two",
    request: mapping.request,
    data: mapping.data,
  });
});
it("移除映射先保护未应用示例，取消后原始文本继续保留", async () => {
  render(<Harness />);
  await screen.findByRole("heading", { name: "订单消息" });
  fireEvent.change(screen.getByRole("textbox", { name: "Kafka 消息示例" }), {
    target: { value: "{unfinished" },
  });
  fireEvent.click(screen.getByRole("button", { name: "移除此映射" }));
  await screen.findByRole("alertdialog", { name: "放弃未应用的输入？" });
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("textbox", { name: "Kafka 消息示例" })).toHaveValue(
    "{unfinished",
  );
  expect(latest).toEqual(initial);
});

it("已应用示例仅保护离开；添加字段并关闭侧栏后可保存，未应用示例仍阻止保存", async () => {
  const candidate: Change = {
    id: "change-one",
    policy_id: "policy-one",
    revision: 1,
    status: "DRAFT",
    bundle: initial,
    base_version: null,
    content_digest: "digest",
    check_report: null,
  };
  const save = vi.spyOn(policyApi, "save").mockResolvedValue(candidate);
  const dirty = vi.fn();
  render(
    <MemoryRouter>
      <ChangeEditor change={candidate} reload={vi.fn()} onDirtyChange={dirty} />
    </MemoryRouter>,
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "Kafka 消息输入" }),
  );
  await screen.findByRole("heading", { name: "订单消息" });
  await applySample();
  await screen.findByText("输入校验通过 · 尚未执行策略");
  fireEvent.change(screen.getByLabelText("新业务字段名"), {
    target: { value: "payload" },
  });
  await chooseSelect("新业务字段来源", "整个消息正文 · object · 必填");
  fireEvent.click(screen.getByRole("button", { name: "添加业务字段" }));
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(
    screen.queryByText("存在未应用输入，请先应用或恢复，再保存、模拟或审核。"),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeEnabled();
  expect(dirty).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole("button", { name: "Kafka 消息输入" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Kafka 消息示例" }), {
    target: { value: "{unfinished" },
  });
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Kafka 消息输入" }));
  await applySample();
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await waitFor(() => expect(save).toHaveBeenCalledOnce());
  expect(save.mock.calls[0][2].kafka_inputs?.entries[0].data).toEqual({
    amount: "/order/amount",
    payload: "",
  });
  expect(save.mock.calls[0][2]).not.toHaveProperty("sample");
});
