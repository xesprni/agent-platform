import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 结构化计划表单的目标契约、时间互斥、失败保留和权限行为。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { ScheduleEditor } from "./ScheduleEditor";
import userEvent from "@testing-library/user-event";
import type { Schedule } from "./types";
const permissions = vi.hoisted(() => ({
  values: ["read", "edit", "execute", "data.read"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (value: string) => permissions.values.includes(value),
  }),
}));
const writes: {
  path: string;
  method: string;
  body: Record<string, unknown>;
}[] = [];
let conflict = false;
let loseNextCreationResponse = false;
const base: Schedule = {
  id: "schedule",
  name: "原计划",
  revision: 7,
  enabled: false,
  target_kind: "RULE_EVALUATION",
  schedule_type: "interval",
  interval_seconds: 60,
  cron_expression: null,
  timezone: "UTC",
  parameters: {
    business_id: "scheduled-order-001",
    policy_id: "policy",
    policy_version: 2,
    payload: { amount: 12 },
  },
  timeout_seconds: 120,
  max_attempts: 3,
  version_mode: "fixed",
};
beforeEach(() => {
  writes.length = 0;
  conflict = false;
  loseNextCreationResponse = false;
  permissions.values = ["read", "edit", "execute", "data.read"];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      const path = String(url).replace("/admin/riskcenter", "");
      if (options?.method === "POST" || options?.method === "PATCH") {
        const body = JSON.parse(String(options.body));
        writes.push({ path, method: options.method, body });
        if (path === "/schedules" && loseNextCreationResponse) {
          loseNextCreationResponse = false;
          throw new TypeError("Failed to fetch");
        }
        if (path.endsWith("/preview"))
          return Response.json({ times: ["2026-10-24T00:00:00Z"] });
        if (conflict)
          return Response.json(
            {
              error: {
                code: "REVISION_CONFLICT",
                message: "计划已被修改，请刷新后重试",
              },
            },
            { status: 409 },
          );
        return Response.json({ ...base, ...body, revision: 8 });
      }
      return Response.json({
        items: [
          {
            id: path.startsWith("/policies")
              ? "policy"
              : path.startsWith("/agents")
                ? "profile"
                : "connection",
            name: "可用资源",
            active_revision: 4,
            active_version: 2,
          },
        ],
        total: 1,
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function submit() {
  const formId = screen
    .getByRole("button", { name: "保存计划" })
    .getAttribute("form");
  const form = formId ? document.getElementById(formId) : null;
  if (!form) throw new Error("计划表单不存在");
  fireEvent.submit(form);
}
const input = async (label: string, value: string) => {
  const options: Record<string, Record<string, string>> = {
    计划类型: { cron: "Cron表达式", interval: "固定间隔" },
    版本策略: {
      active: "创建 run 时固定当前发布版本",
      fixed: "参数内指定固定版本",
    },
    目标类型: {
      AGENT_ANALYSIS: "Agent 历史分析",
      REPLAY: "历史回放",
      DATA_SCAN: "数据扫描",
    },
    "分析 Agent": { profile: "可用资源" },
    扫描连接: { connection: "可用资源" },
    来源完整性: {
      append_only: "来源明确保证严格追加",
      watermark: "数据可能迟到，要求完整摄入水位",
    },
  };
  const targetLabels = [
    "分析 Agent",
    "扫描连接",
    "来源完整性",
    "固定 Workflow 版本",
    "固定 Agent 发布修订",
    "分析任务说明",
    "原运行编号",
    "候选变更编号（留空复核原版本）",
    "参数化扫描 SQL",
    "初始事件时间（ISO 8601，含时区）",
    "完整摄入水位路径",
  ];
  if (label === "版本策略")
    fireEvent.click(screen.getByRole("tab", { name: "运行限制" }));
  else if (targetLabels.includes(label))
    fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  const option = options[label]?.[value];
  if (option) await chooseSelect(label, option);
  else fireEvent.change(screen.getByLabelText(label), { target: { value } });
};

it("已启用计划的创建回执丢失后锁定草稿，确认重用同一个键和完整请求", async () => {
  const saved = vi.fn();
  render(<ScheduleEditor onSaved={saved} onCancel={vi.fn()} />);
  await input("名称", "每日回放");
  await input("目标类型", "REPLAY");
  await input("原运行编号", "source");
  fireEvent.click(screen.getByRole("tab", { name: "运行限制" }));
  fireEvent.click(screen.getByRole("switch", { name: "启用计划" }));
  loseNextCreationResponse = true;
  submit();
  const confirm = await screen.findByRole("button", { name: "确认创建结果" });
  expect(screen.getByLabelText("名称")).toBeDisabled();
  expect(saved).not.toHaveBeenCalled();
  expect(writes[0]).toMatchObject({
    path: "/schedules",
    method: "POST",
    body: {
      name: "每日回放",
      enabled: true,
      idempotency_key: expect.any(String),
    },
  });
  await userEvent.click(confirm);
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(writes).toHaveLength(2);
  expect(writes[1]).toEqual(writes[0]);
});

it("interval改cron会PATCH清空interval，active模式不携带旧固定版本", async () => {
  const saved = vi.fn();
  render(<ScheduleEditor editing={base} onSaved={saved} onCancel={vi.fn()} />);
  await input("计划类型", "cron");
  await input("Cron（分 时 日 月 星期）", "15 * * * *");
  await input("版本策略", "active");
  submit();
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(writes[0]).toMatchObject({
    method: "PATCH",
    path: "/schedules/schedule",
    body: {
      expected_revision: 7,
      schedule_type: "cron",
      cron_expression: "15 * * * *",
      interval_seconds: null,
      version_mode: "active",
      parameters: { policy_id: "policy", payload: { amount: 12 } },
    },
  });
  expect(writes[0].body.parameters).not.toHaveProperty("policy_version");
});
it("cron改interval显式清空cron，固定版本按用户输入保存", async () => {
  render(
    <ScheduleEditor
      editing={{
        ...base,
        schedule_type: "cron",
        interval_seconds: null,
        cron_expression: "0 * * * *",
      }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  await input("计划类型", "interval");
  await input("间隔（秒）", "90");
  await input("固定 Workflow 版本", "9");
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body).toMatchObject({
    cron_expression: null,
    interval_seconds: 90,
    parameters: { policy_version: 9 },
  });
});
it("保存冲突保留名称与输入，不触发关闭或重置", async () => {
  conflict = true;
  const saved = vi.fn();
  render(<ScheduleEditor editing={base} onSaved={saved} onCancel={vi.fn()} />);
  await input("名称", "保留我的修改");
  await input("固定 Workflow 版本", "8");
  submit();
  await screen.findByText(/计划已被修改/);
  expect(screen.getByLabelText("名称")).toHaveValue("保留我的修改");
  expect(screen.getByLabelText("固定 Workflow 版本")).toHaveValue(8);
  expect(saved).not.toHaveBeenCalled();
});
it("切换Agent目标不携带隐藏扫描配置，固定Agent修订进入parameters", async () => {
  render(
    <ScheduleEditor
      editing={{
        ...base,
        parameters: { ...base.parameters, scan: { unfinished: true } },
      }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  await input("目标类型", "AGENT_ANALYSIS");
  await screen.findByLabelText("分析 Agent");
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  await findSelectOption("分析 Agent", "可用资源");
  await input("分析 Agent", "profile");
  await input("固定 Agent 发布修订", "4");
  await input("分析任务说明", "分析固定窗口证据");
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({
    profile_id: "profile",
    profile_revision: 4,
    content: "分析固定窗口证据",
  });
  expect(writes[0].body.parameters).not.toHaveProperty("scan");
});
it("回放使用显式源运行和候选，移除其他目标的隐藏引用", async () => {
  render(
    <ScheduleEditor editing={base} onSaved={vi.fn()} onCancel={vi.fn()} />,
  );
  await input("目标类型", "REPLAY");
  await input("原运行编号", "source-run");
  await input("候选变更编号（留空复核原版本）", "candidate");
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({
    source_run_id: "source-run",
    candidate_change_id: "candidate",
  });
  expect(writes[0].body.parameters).not.toHaveProperty("policy_id");
});
it("扫描默认要求水位，固定连接实际修订、带时区游标和参数化SQL保持一致", async () => {
  render(
    <ScheduleEditor
      editing={{ ...base, target_kind: "DATA_SCAN" }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  await findSelectOption("扫描连接", "可用资源");
  await input("扫描连接", "connection");
  await input(
    "参数化扫描 SQL",
    "SELECT * FROM events WHERE ts > :cursor_event_time AND ts < :window_end ORDER BY ts, id",
  );
  await input("初始事件时间（ISO 8601，含时区）", "2026-10-23T00:00:00Z");
  submit();
  await screen.findByText(/可迟到数据必须配置完整摄入水位路径/);
  expect(writes).toHaveLength(0);
  await input("完整摄入水位路径", "watermark");
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({
    scan: {
      connection_id: "connection",
      connection_revision: 4,
      source_consistency: "watermark",
      operation: {
        connection_ref: "connection",
        quality: { watermark_path: "watermark" },
      },
      initial_cursor: { event_time: "2026-10-23T00:00:00Z" },
    },
  });
});
it("严格追加显式选择无需水位，但无时区游标不能提交", async () => {
  render(
    <ScheduleEditor
      editing={{
        ...base,
        target_kind: "DATA_SCAN",
        parameters: {
          policy_id: "policy",
          policy_version: 1,
          scan: {
            connection_id: "connection",
            connection_revision: 1,
            operation: {
              connection_ref: "connection",
              query: "SELECT * FROM events",
            },
            initial_cursor: { event_time: "2026-10-23T00:00:00" },
          },
        },
      }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  await input("来源完整性", "append_only");
  submit();
  await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
  expect(writes).toHaveLength(0);
  await input("初始事件时间（ISO 8601，含时区）", "2026-10-23T00:00:00+08:00");
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({
    scan: { source_consistency: "append_only" },
  });
});
it("只读以及缺execute的新建用户不能绕过disabled提交", async () => {
  permissions.values = ["read"];
  const view = render(
    <ScheduleEditor editing={base} onSaved={vi.fn()} onCancel={vi.fn()} />,
  );
  expect(screen.getByRole("button", { name: "保存计划" })).toBeDisabled();
  await userEvent.click(screen.getByRole("combobox", { name: "时区" }));
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  submit();
  expect(writes).toHaveLength(0);
  view.unmount();
  permissions.values = ["read", "edit"];
  render(<ScheduleEditor onSaved={vi.fn()} onCancel={vi.fn()} />);
  submit();
  expect(writes).toHaveLength(0);
});
it("时间字段改变后旧预览不再冒充当前计划", async () => {
  render(
    <ScheduleEditor editing={base} onSaved={vi.fn()} onCancel={vi.fn()} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "预览未来执行时刻" }));
  await screen.findByRole("list", { name: "未来执行时刻" });
  await input("间隔（秒）", "3600");
  expect(
    screen.queryByRole("list", { name: "未来执行时刻" }),
  ).not.toBeInTheDocument();
});

it("完整时区目录可搜索别名并按标准标识保存，不依赖浏览器时区目录", async () => {
  const user = userEvent.setup();
  const saved = vi.fn();
  render(<ScheduleEditor editing={base} onSaved={saved} onCancel={vi.fn()} />);
  const trigger = screen.getByRole("combobox", { name: "时区" });
  trigger.focus();
  await user.keyboard("{ArrowDown}");
  const search = screen.getByRole("combobox", { name: "搜索时区" });
  expect(search).toHaveFocus();
  await user.type(search, "US/Eastern");
  expect(screen.getAllByRole("option")).toHaveLength(1);
  await user.keyboard("{Enter}");
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveTextContent("US/Eastern");
  await user.click(screen.getByRole("button", { name: "保存计划" }));
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(writes[0].body.timezone).toBe("US/Eastern");
});

it("必选目标缺失时保存零请求，键盘选定后才保存真实引用", async () => {
  const user = userEvent.setup();
  render(
    <ScheduleEditor
      editing={{
        ...base,
        parameters: { policy_id: "", business_id: "scheduled-order-001" },
        version_mode: "active",
      }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  await user.click(screen.getByRole("button", { name: "保存计划" }));
  expect(writes).toHaveLength(0);
  expect(await screen.findByRole("alert")).toHaveTextContent("请选择一个选项");
  const target = screen.getByRole("combobox", { name: "关联 Workflow" });
  await waitFor(() => expect(target).toHaveFocus());
  await waitFor(() =>
    expect(screen.getByRole("tab", { name: "目标与输入" })).toHaveAttribute(
      "aria-selected",
      "true",
    ),
  );
  await findSelectOption(target, "可用资源");
  await user.keyboard("{End}{Enter}");
  expect(target).toHaveTextContent("可用资源");
  await user.click(screen.getByRole("button", { name: "保存计划" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({ policy_id: "policy" });
});

it("旧配置的时区原值不会被目录或浏览器默认值覆盖", async () => {
  render(
    <ScheduleEditor
      editing={{ ...base, timezone: "Asia/Calcutta" }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  expect(screen.getByRole("combobox", { name: "时区" })).toHaveTextContent(
    "Asia/Calcutta",
  );
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.timezone).toBe("Asia/Calcutta");
});

it("规则计划业务 ID 必填且独立保存，非法编号不清除输入", async () => {
  render(
    <ScheduleEditor
      editing={{
        ...base,
        parameters: { policy_id: "policy", policy_version: 2 },
      }}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  submit();
  expect(await screen.findByText("请填写业务 ID。")).toBeVisible();
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: " scheduled-order" },
  });
  submit();
  expect(await screen.findByText("业务 ID 不能包含首尾空白。")).toBeVisible();
  expect(screen.getByLabelText("业务 ID")).toHaveValue(" scheduled-order");
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "scheduled-Order-0001" },
  });
  submit();
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body.parameters).toMatchObject({
    business_id: "scheduled-Order-0001",
  });
});
