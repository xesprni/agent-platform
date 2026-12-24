/** 消息页面验证服务端筛选、原文权限和已提交动作的只读恢复。 */
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { chooseSelect } from "../../test-support/select";
import { MessagesPage } from "./MessagesPage";
import { MessageDetail } from "./MessageDetail";
const auth = vi.hoisted(() => ({
  permissions: ["read", "data.read", "execute"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant" },
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
const message = {
  id: "message-1",
  source_id: "input-one",
  topic: "workflow-events",
  partition: 0,
  offset: 42,
  payload_digest: "digest",
  status: "ACCEPTED",
  run_id: "run-1",
  error_code: null,
  created_at: "2026-10-27T01:00:00Z",
  updated_at: null,
  policy_id: "policy-1",
  policy_name: "交易策略",
  scenario: "payment",
  payload_size: 20,
  metadata_size: 0,
  storage_status: "AVAILABLE",
  broker_timestamp: null,
  submit_attempts: 1,
  next_attempt_at: null,
};
const receipt = {
  id: "operation-1",
  message_id: message.id,
  action: "REPROCESS",
  status: "ACCEPTED",
  run_id: "run-2",
  source_run_id: "run-1",
  actor_id: "operator",
  version_mode: "ORIGINAL",
  error_code: null,
  created_at: message.created_at,
};
let reads: string[];
let writes: { url: string; body: unknown }[];
let failRefresh: boolean;
let failedOperation: boolean;
let messageStatus: string;
let messageError: string | null;
let attemptStatus: string | undefined;
let sourceBusinessId: string | null;
beforeEach(() => {
  auth.permissions = ["read", "data.read", "execute"];
  reads = [];
  writes = [];
  failRefresh = false;
  failedOperation = false;
  messageStatus = message.status;
  messageError = null;
  attemptStatus = undefined;
  sourceBusinessId = "message-order-001";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        writes.push({ url, body: JSON.parse(String(init.body)) });
        return Response.json(
          failedOperation
            ? {
                ...receipt,
                status: "FAILED",
                run_id: null,
                error_code: "VERSION_UNAVAILABLE",
              }
            : receipt,
        );
      }
      reads.push(url);
      if (url.endsWith("/runs/run-1"))
        return Response.json({
          id: "run-1",
          business_id: sourceBusinessId,
          status: "SUCCEEDED",
        });
      if (url.includes("/statistics?"))
        return Response.json({
          total_messages: 1,
          stored_bytes: 20,
          pending_messages: 0,
          rejected_messages: 0,
          unavailable_payloads: 0,
          oldest_pending_at: null,
        });
      if (url.includes("/policies"))
        return Response.json(
          url.includes("/policy-1")
            ? { id: "policy-1", name: "交易策略" }
            : { items: [{ id: "policy-1", name: "交易策略" }], total: 1 },
        );
      if (url.endsWith("/payload"))
        return Response.json({
          message_id: message.id,
          storage_status: "AVAILABLE",
          value_text: "<message>原始内容</message>",
          value_base64: "eA==",
          key_base64: null,
          headers: [],
          payload_size: 20,
          metadata_size: 0,
        });
      if (url.includes("/attempts") && attemptStatus)
        return Response.json({
          items: [
            {
              id: "attempt-1",
              attempt: 1,
              status: attemptStatus,
              error_code: null,
              actor_id: "operator",
              created_at: message.created_at,
            },
          ],
          total: 1,
        });
      if (url.includes("/operations") || url.includes("/attempts"))
        return Response.json({ items: [], total: 0 });
      if (url.includes("/kafka/messages?"))
        return Response.json({ items: [message], total: 100 });
      if (url.endsWith("/kafka/messages/message-1")) {
        if (failRefresh && writes.length)
          return Response.json(
            { error: { code: "TEMPORARY", message: "读取暂时失败" } },
            { status: 503 },
          );
        return Response.json({
          ...message,
          status: messageStatus,
          error_code: messageError,
        });
      }
      throw new Error(`未预期请求 ${url}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/messages", element: <MessagesPage /> },
      { path: "/messages/:id", element: <MessageDetail /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
async function messageAction(label: string) {
  fireEvent.click(await screen.findByRole("button", { name: "消息恢复操作" }));
  return screen.findByRole("menuitem", { name: label });
}
it("按策略与未归类互斥筛选，目录不请求原文", async () => {
  const router = mount("/messages?page=3");
  await screen.findByText("workflow-events · 0:42");
  await screen.findByText("20 字节");
  await chooseSelect("策略筛选", "交易策略");
  await waitFor(() =>
    expect(
      reads.some(
        (url) => url.includes("policy_id=policy-1") && url.includes("offset=0"),
      ),
    ).toBe(true),
  );
  fireEvent.click(screen.getByLabelText("仅未归类消息"));
  await waitFor(() =>
    expect(router.state.location.search).toContain("unclassified=true"),
  );
  expect(router.state.location.search).not.toContain("policy_id");
  expect(reads.some((url) => url.endsWith("/payload"))).toBe(false);
});
it("原文仅选中章节后读取，内容作为文本呈现", async () => {
  mount("/messages/message-1");
  await screen.findByText("接收与处理事实");
  expect(reads.some((url) => url.endsWith("/payload"))).toBe(false);
  await userEvent.click(screen.getByRole("tab", { name: "原始消息" }));
  await screen.findByText("<message>原始内容</message>");
  expect(document.querySelector("message")).toBeNull();
});
it("没有data.read的深链不会请求原文或提供恢复动作", async () => {
  auth.permissions = ["read", "execute"];
  mount("/messages/message-1?view=payload");
  await screen.findByText(
    "当前身份无原文及消息操作证据读取权限，消息摘要仍可查看。",
  );
  expect(reads.some((url) => url.endsWith("/payload"))).toBe(false);
  expect(screen.queryByRole("button", { name: "重新处理" })).toBeNull();
});
it("重新处理接受后刷新失败保留对话框，后续仅重读", async () => {
  failRefresh = true;
  mount("/messages/message-1");
  fireEvent.click(await messageAction("重新处理"));
  await screen.findByText("message-order-001");
  fireEvent.click(screen.getByRole("button", { name: "确认重新处理" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(screen.getByRole("button", { name: "关闭" })).toBeEnabled();
  expect(writes).toHaveLength(1);
  expect(writes[0].body).toMatchObject({ version_mode: "ORIGINAL" });
  failRefresh = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取消息状态" }));
  await waitFor(() =>
    expect(screen.queryByText(/操作已提交，但状态刷新失败/)).toBeNull(),
  );
  expect(writes).toHaveLength(1);
  expect(
    screen.getByRole("link", { name: "查看本次运行证据" }).getAttribute("href"),
  ).toContain("/runs/run-2");
});

it.each([
  ["MESSAGE_SUBMIT_EXHAUSTED", true],
  ["INVALID_JSON", false],
])("被拒绝消息 %s 的人工重试资格为 %s", async (errorCode, retryable) => {
  messageStatus = "REJECTED";
  messageError = errorCode;
  mount("/messages/message-1");
  const button = await messageAction("重试提交");
  if (retryable) expect(button).toBeEnabled();
  else expect(button).toBeDisabled();
});
it("持久失败回执不显示操作成功或伪造运行链接", async () => {
  failedOperation = true;
  mount("/messages/message-1");
  fireEvent.click(await messageAction("重新处理"));
  await screen.findByText("message-order-001");
  fireEvent.click(screen.getByRole("button", { name: "确认重新处理" }));
  await screen.findByText(/操作未完成：VERSION_UNAVAILABLE/);
  expect(screen.queryByText("操作已接受。")).toBeNull();
  expect(screen.queryByRole("link", { name: "查看本次运行证据" })).toBeNull();
});

function assertVisibleFilters() {
  expect(screen.getByLabelText("来源编号")).toBeVisible();
  expect(screen.getByLabelText("接收时间范围")).toBeVisible();
  expect(screen.queryByRole("button", { name: "来源与时间筛选" })).toBeNull();
}
async function openRange() {
  assertVisibleFilters();
  fireEvent.click(screen.getByLabelText("接收时间范围"));
  await screen.findByLabelText("开始时间");
}
async function setRangeDraft(start: string, end: string) {
  await openRange();
  fireEvent.change(screen.getByLabelText("开始时间"), {
    target: { value: start },
  });
  fireEvent.change(screen.getByLabelText("结束时间"), {
    target: { value: end },
  });
  fireEvent.click(screen.getByRole("button", { name: "确定范围" }));
}
it("单个时间范围下拉一次编辑两端，应用前零查询并重置页码", async () => {
  const router = mount("/messages?page=3");
  await screen.findByText("workflow-events · 0:42");
  assertVisibleFilters();
  expect(screen.queryByLabelText("接收开始时间")).toBeNull();
  expect(screen.queryByLabelText("接收结束时间")).toBeNull();
  const before = reads.length;
  await setRangeDraft("2026-10-27 09:30:15", "2026-10-27 10:30:15");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(reads).toHaveLength(before);
  fireEvent.click(screen.getByRole("button", { name: "应用范围" }));
  await waitFor(() =>
    expect(router.state.location.search).toContain("created_from"),
  );
  const params = new URLSearchParams(router.state.location.search);
  expect(params.get("created_from")).toBe(
    new Date("2026-10-27T09:30:15").toISOString(),
  );
  expect(params.get("created_to")).toBe(
    new Date("2026-10-27T10:30:15").toISOString(),
  );
  expect(params.has("page")).toBe(false);
  await waitFor(() =>
    expect(reads.some((url) => url.includes("created_from="))).toBe(true),
  );
});

it("范围下拉统一拒绝无效日期和倒置，保留两端且不查询", async () => {
  const router = mount("/messages");
  await screen.findByText("workflow-events · 0:42");
  const before = reads.length;
  await openRange();
  fireEvent.change(screen.getByLabelText("开始时间"), {
    target: { value: "2026-02-30 09:30" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确定范围" }));
  await screen.findByText(/不是有效的本地日期时间/);
  expect(screen.getByLabelText("开始时间")).toHaveValue("2026-02-30 09:30");
  expect(reads).toHaveLength(before);
  fireEvent.change(screen.getByLabelText("开始时间"), {
    target: { value: "2026-10-27 10:30" },
  });
  fireEvent.change(screen.getByLabelText("结束时间"), {
    target: { value: "2026-10-27 09:30" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确定范围" }));
  expect(
    await screen.findByText(/开始时间不能晚于结束时间/),
  ).toBeInTheDocument();
  expect(reads).toHaveLength(before);
  expect(router.state.location.search).toBe("");
});

it("旧offset微秒深链初载不改URL，下拉未修改确定仍保留原精度", async () => {
  const original = "2026-10-27T09:30:15.123456+08:00";
  const search = new URLSearchParams({
    created_from: original,
    source_id: "input-one",
  });
  const router = mount(`/messages?${search}`);
  await screen.findByText("workflow-events · 0:42");
  expect(
    new URLSearchParams(router.state.location.search).get("created_from"),
  ).toBe(original);
  await openRange();
  fireEvent.click(screen.getByRole("button", { name: "确定范围" }));
  fireEvent.click(screen.getByRole("button", { name: "应用范围" }));
  await waitFor(() =>
    expect(
      new URLSearchParams(router.state.location.search).get("created_from"),
    ).toBe(original),
  );
  fireEvent.click(screen.getByRole("button", { name: "重置来源与时间筛选" }));
  await waitFor(() => expect(router.state.location.search).toBe(""));
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue("");
  expect(screen.getByLabelText("结束时间")).toHaveValue("");
});

it("改变高频策略筛选保留尚未应用的来源与时间范围", async () => {
  mount("/messages");
  await screen.findByText("workflow-events · 0:42");
  assertVisibleFilters();
  fireEvent.change(screen.getByLabelText("来源编号"), {
    target: { value: "draft-source" },
  });
  await setRangeDraft("2026-10-27 09:30", "");
  await chooseSelect("策略筛选", "交易策略");
  expect(screen.getByLabelText("来源编号")).toHaveValue("draft-source");
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue("2026-10-27 09:30");
});

it("非法旧日期深链就地提示且不向消息或统计端点发请求", async () => {
  mount("/messages?created_from=2026-02-30T00%3A00%3A00Z");
  await screen.findByText(/不是有效日期时间/);
  expect(reads.some((url) => url.includes("/kafka/messages"))).toBe(false);
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue("2026-02-30T00:00:00Z");
});

it("范围统一取消不改草稿，统一清空后应用移除两端", async () => {
  const original = new URLSearchParams({
    created_from: "2026-10-27T01:30:00Z",
    created_to: "2026-10-27T02:30:00Z",
  });
  const router = mount(`/messages?${original}`);
  await screen.findByText("workflow-events · 0:42");
  await openRange();
  const before = reads.length;
  const previous = screen.getByLabelText("开始时间").getAttribute("value");
  fireEvent.change(screen.getByLabelText("开始时间"), {
    target: { value: "2026-10-28 09:30" },
  });
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(reads).toHaveLength(before);
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue(previous);
  fireEvent.click(screen.getByRole("button", { name: "清空范围" }));
  expect(reads).toHaveLength(before);
  fireEvent.click(screen.getByRole("button", { name: "应用范围" }));
  await waitFor(() => expect(router.state.location.search).toBe(""));
});

it("时间范围经POP和forward恢复对应的已应用值", async () => {
  const first = "2026-10-27T01:30:00Z";
  const router = mount(
    `/messages?${new URLSearchParams({ created_from: first })}`,
  );
  await screen.findByText("workflow-events · 0:42");
  await openRange();
  const original = screen.getByLabelText("开始时间").getAttribute("value");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await setRangeDraft("2026-10-28 09:30:00", "");
  fireEvent.click(screen.getByRole("button", { name: "应用范围" }));
  await waitFor(() =>
    expect(
      new URLSearchParams(router.state.location.search).get("created_from"),
    ).not.toBe(first),
  );
  await act(async () => {
    await router.navigate(-1);
  });
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue(original);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await act(async () => {
    await router.navigate(1);
  });
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue(
    "2026-10-28 09:30:00.000",
  );
});

it("范围下拉原样确认DST回拨合法区间，仍按原offset查询", async () => {
  vi.stubEnv("TZ", "America/New_York");
  try {
    const start = "2026-11-01T01:30:00-04:00",
      end = "2026-11-01T01:15:00-05:00";
    const router = mount(
      `/messages?${new URLSearchParams({ created_from: start, created_to: end })}`,
    );
    await screen.findByText("workflow-events · 0:42");
    await openRange();
    expect(screen.getByLabelText("开始时间")).toHaveValue(
      "2026-11-01 01:30:00",
    );
    expect(screen.getByLabelText("结束时间")).toHaveValue(
      "2026-11-01 01:15:00",
    );
    fireEvent.click(screen.getByRole("button", { name: "确定范围" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "应用范围" }));
    const params = new URLSearchParams(router.state.location.search);
    expect(params.get("created_from")).toBe(start);
    expect(params.get("created_to")).toBe(end);
  } finally {
    vi.unstubAllEnvs();
  }
});

it.each([
  ["REJECTED", "已拒绝"],
  ["SUBMIT_RETRY_WAIT", "等待重新提交"],
])("提交尝试%s使用消息状态中文语义", async (status, label) => {
  attemptStatus = status;
  mount("/messages/message-1?view=attempts");
  expect(await screen.findByText(label)).toBeInTheDocument();
  expect(screen.queryByText(status)).toBeNull();
});

it("来源与时间始终显示，重置同时清除未应用草稿", async () => {
  const router = mount("/messages");
  await screen.findByText("workflow-events · 0:42");
  assertVisibleFilters();
  fireEvent.change(screen.getByLabelText("来源编号"), {
    target: { value: "draft-source" },
  });
  await setRangeDraft("2026-10-27 09:30", "");
  fireEvent.click(screen.getByRole("button", { name: "重置来源与时间筛选" }));
  expect(screen.getByLabelText("来源编号")).toHaveValue("");
  await openRange();
  expect(screen.getByLabelText("开始时间")).toHaveValue("");
  expect(router.state.location.search).toBe("");
});

it("历史源缺业务 ID 时重新处理必须显式填写，原消息不被改写", async () => {
  sourceBusinessId = null;
  mount("/messages/message-1");
  fireEvent.click(await messageAction("重新处理"));
  await screen.findByLabelText("业务 ID");
  fireEvent.click(screen.getByRole("button", { name: "确认重新处理" }));
  expect(await screen.findByText("请填写业务 ID。")).toBeVisible();
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "legacy-message-order-001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认重新处理" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body).toMatchObject({
    business_id: "legacy-message-order-001",
    version_mode: "ORIGINAL",
  });
});
