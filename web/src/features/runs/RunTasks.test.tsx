import { chooseSelect } from "../../test-support/select";
/** 评估与回放使用真实表单/路由；验证固定请求键、真实回执和只读重试。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import {
  createMemoryRouter,
  RouterProvider,
  useLocation,
  useParams,
} from "react-router-dom";
import { RunCreatePage } from "./RunCreatePage";
import { RunsPage } from "./RunsPage";
import { RunDetail } from "./RunDetail";
const auth = vi.hoisted(() => ({
  permissions: ["read", "execute", "data.read"],
  id: "user-a",
  listeners: new Set<() => void>(),
}));
vi.mock("../auth/AuthProvider", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useAuth: () => {
      const identity = useSyncExternalStore(
        (listener) => {
          auth.listeners.add(listener);
          return () => {
            auth.listeners.delete(listener);
          };
        },
        () => `${auth.id}:${auth.permissions.join(",")}`,
      );
      return {
        user: { tenant_id: "tenant", id: identity },
        can: (permission: string) => auth.permissions.includes(permission),
      };
    },
  };
});
vi.mock("./RunGraph", () => ({ RunGraph: () => <div>固定运行图</div> }));
let writes: { path: string; body: Record<string, unknown> }[];
let reads: string[];
let failWrite = false;
let failRead = false;
let resolveWrite: ((value: Response) => void) | undefined;
let delay = false;
let sourceBusinessId: string | null = "order-001";
const run = {
  id: "created-run",
  business_id: "order-001",
  kind: "POLICY",
  status: "SUCCEEDED",
  result: { decision: "PASS" },
};
function Destination() {
  const { id } = useParams();
  const location = useLocation();
  return (
    <>
      <h1>运行 {id}</h1>
      <span>{location.search}</span>
    </>
  );
}
function RunRoute({ detail }: { detail: boolean }) {
  const { id } = useParams();
  return id === "source-run" && detail ? <RunDetail /> : <Destination />;
}
function mount(
  path = "/runs/new?returnTo=%2Fruns%3Fstatus%3DFAILED%26page%3D3",
  detail = false,
) {
  const router = createMemoryRouter(
    [
      { path: "/runs", element: <RunsPage /> },
      { path: "/runs/new", element: <RunCreatePage /> },
      { path: "/runs/:id", element: <RunRoute detail={detail} /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
function fill() {
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "order-001" },
  });
  fireEvent.change(screen.getByLabelText("业务分类"), {
    target: { value: "credit" },
  });
  fireEvent.change(screen.getByLabelText("业务主体编号"), {
    target: { value: "subject" },
  });
}

it("输入章节与请求参数保留同一表单，隐藏必填错误返回参数且不提交", async () => {
  mount();
  fireEvent.click(screen.getByRole("tab", { name: "输入数据" }));
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  expect(screen.getByRole("tab", { name: "请求参数" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByLabelText("业务分类")).toBeVisible();
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("tab", { name: "输入数据" }));
  fireEvent.change(screen.getByLabelText("输入 data"), {
    target: { value: "{待修正" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "请求参数" }));
  expect(screen.getByRole("button", { name: "提交评估" })).toBeDisabled();
  fireEvent.click(screen.getByRole("tab", { name: "输入数据" }));
  expect(screen.getByLabelText("输入 data")).toHaveValue("{待修正");
});
beforeEach(() => {
  writes = [];
  reads = [];
  failWrite = false;
  failRead = false;
  delay = false;
  sourceBusinessId = "order-001";
  resolveWrite = undefined;
  auth.permissions = ["read", "execute", "data.read"];
  auth.id = "user-a";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/platform", "");
      if (options?.method === "POST") {
        writes.push({
          path,
          body:
            typeof options.body === "string" ? JSON.parse(options.body) : {},
        });
        if (delay)
          return new Promise<Response>((done) => {
            resolveWrite = done;
          });
        if (failWrite)
          return Response.json(
            { error: { code: "CONFLICT", message: "执行暂失败" } },
            { status: 409 },
          );
        return Response.json(
          path === "/replays"
            ? {
                run_id: "replay-run",
                source_run_id: "source-run",
                status: "SUCCEEDED",
              }
            : run,
        );
      }
      reads.push(path);
      if (failRead && writes.length)
        return Response.json(
          { error: { code: "UNAVAILABLE", message: "读取暂失败" } },
          { status: 503 },
        );
      if (path.endsWith("/trace")) return Response.json({ trace: [] });
      if (path.startsWith("/runs?"))
        return Response.json({ items: [run], total: 60 });
      return Response.json({
        ...run,
        id: path.split("/").at(-1),
        ...(path === "/runs/source-run"
          ? { business_id: sourceBusinessId }
          : {}),
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("Workflow 运行目录保留状态和分页，只链接 Trace 且零写入", async () => {
  const router = mount("/runs?policy_id=policy-a&status=FAILED&page=3");
  const runLink = await screen.findByRole("link", { name: /^运行 / });
  expect(runLink).toHaveAttribute(
    "href",
    expect.stringContaining("/runs/created-run?view=nodes"),
  );
  expect(reads).toContain(
    "/runs?offset=50&limit=25&status=FAILED&kind=RULE&policy_id=policy-a",
  );
  expect(
    screen.queryByRole("link", { name: "提交评估" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  await chooseSelect("状态筛选", "运行中");
  expect(router.state.location.search).toBe(
    "?policy_id=policy-a&status=RUNNING",
  );
  expect(writes).toHaveLength(0);
});
it("页容量调整重置页码，保留状态和 Workflow 运行范围", async () => {
  const router = mount("/runs?policy_id=policy-a&status=FAILED&page=2");
  await screen.findByRole("link", { name: /^运行 / });
  expect(screen.getByRole("combobox", { name: "每页条数" })).toHaveTextContent(
    "25 条/页",
  );
  for (const size of [10, 50, 100, 25]) {
    await screen.findByRole("combobox", { name: "每页条数" });
    await chooseSelect("每页条数", `${size} 条/页`);
    await waitFor(() =>
      expect(reads).toContain(
        `/runs?offset=0&limit=${size}&status=FAILED&kind=RULE&policy_id=policy-a`,
      ),
    );
    const params = new URLSearchParams(router.state.location.search);
    expect(params.has("page")).toBe(false);
    expect(params.get("status")).toBe("FAILED");
    if (size === 100)
      expect(
        await screen.findByRole("button", { name: "下一页" }),
      ).toBeDisabled();
  }
  expect(writes).toHaveLength(0);
});
it("旧回放目录链接仍只查询 Workflow，浏览器返回保留状态和页容量", async () => {
  const router = mount(
    "/runs?policy_id=policy-a&kind=REPLAY&pageSize=10&page=2",
  );
  const link = await screen.findByRole("link", { name: /^运行 / });
  expect(reads).toContain(
    "/runs?offset=10&limit=10&kind=RULE&policy_id=policy-a",
  );
  expect(
    new URL(
      link.getAttribute("href") ?? "",
      "https://test.local",
    ).searchParams.get("returnTo"),
  ).toBe("/runs?policy_id=policy-a&kind=REPLAY&pageSize=10&page=2");
  fireEvent.click(link);
  await screen.findByRole("heading", { name: "运行 created-run" });
  await act(async () => {
    await router.navigate(-1);
  });
  expect(await screen.findByText("第 2 页")).toBeInTheDocument();
});
it.each(["0", "20", "1000", "abc"])(
  "运行目录非法页容量%s回到默认容量，忽略旧类型参数",
  async (size) => {
    mount(`/runs?policy_id=policy-a&kind=UNKNOWN&pageSize=${size}`);
    await screen.findByRole("link", { name: /^运行 / });
    expect(reads).toContain(
      "/runs?offset=0&limit=25&kind=RULE&policy_id=policy-a",
    );
  },
);
it("未应用 JSON 的离页取消保稿，确认离开不提交", async () => {
  const router = mount();
  fireEvent.click(screen.getByRole("tab", { name: "输入数据" }));
  fireEvent.change(screen.getByLabelText("输入 data"), {
    target: { value: "{invalid" },
  });
  fireEvent.click(screen.getByRole("link", { name: "返回列表" }));
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("输入 data")).toHaveValue("{invalid");
  fireEvent.click(screen.getByRole("link", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await waitFor(() => expect(router.state.location.pathname).toBe("/runs"));
  expect(writes).toHaveLength(0);
});
it("失败保留同一请求 ID，成功解析真实运行并返回原筛选", async () => {
  failWrite = true;
  const router = mount();
  fill();
  const requestId = screen.getByLabelText("请求编号").getAttribute("value");
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("执行暂失败");
  expect(screen.getByLabelText("业务分类")).toHaveValue("credit");
  failWrite = false;
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  await screen.findByRole("heading", { name: "运行 created-run" });
  expect(writes[0].body.request_id).toBe(requestId);
  expect(writes[1].body).toEqual(writes[0].body);
  expect(router.state.location.search).toContain(
    "returnTo=%2Fruns%3Fstatus%3DFAILED%26page%3D3",
  );
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});
it("评估提交后读取失败重试只 GET，不重复 POST", async () => {
  failRead = true;
  mount();
  fill();
  const submit = screen.getByRole("button", { name: "提交评估" });
  fireEvent.click(submit);
  fireEvent.click(submit);
  expect(await screen.findByRole("alert")).toHaveTextContent("操作已提交");
  expect(writes).toHaveLength(1);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取运行" }));
  await screen.findByRole("heading", { name: "运行 created-run" });
  expect(writes).toHaveLength(1);
});
it("生成新 ID 更新本次标识；无执行权限深链给出状态", async () => {
  mount();
  const previous = screen.getByLabelText("请求编号").getAttribute("value");
  fireEvent.click(screen.getByRole("button", { name: "高级请求参数" }));
  fireEvent.click(screen.getByRole("button", { name: "生成新请求 ID" }));
  expect(screen.getByLabelText("请求编号")).not.toHaveValue(previous);
  act(() => {
    auth.permissions = ["read"];
    auth.listeners.forEach((listener) => listener());
  });
  expect(await screen.findByText(/当前账号无执行权限/)).toBeInTheDocument();
  expect(writes).toHaveLength(0);
});
it("在途身份变化后旧成功不能导航抢回", async () => {
  delay = true;
  const router = mount();
  fill();
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  act(() => {
    auth.id = "other";
    auth.listeners.forEach((listener) => listener());
  });
  await act(async () => resolveWrite?.(Response.json(run)));
  expect(router.state.location.pathname).toBe("/runs/new");
  expect(screen.getByLabelText("业务分类")).toHaveValue("");
});
it("回放只在源对象抽屉中填写；脏取消保留，放弃关闭零写入", async () => {
  mount("/runs/source-run", true);
  fireEvent.click(await screen.findByRole("tab", { name: "固定策略图" }));
  await screen.findByText("固定运行图");
  expect(
    screen.queryByLabelText("候选变更 ID（留空复核原版本）"),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "快照回放" }));
  fireEvent.change(screen.getByLabelText("候选变更 ID（留空复核原版本）"), {
    target: { value: "candidate-a" },
  });
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("候选变更 ID（留空复核原版本）")).toHaveValue(
    "candidate-a",
  );
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(writes).toHaveLength(0);
});
it("回放失败同次重试保留源运行/幂等键；实际回执后读取失败只重读", async () => {
  failWrite = true;
  const router = mount("/runs/source-run?returnTo=%2Fruns%3Fpage%3D2", true);
  fireEvent.click(await screen.findByRole("tab", { name: "固定策略图" }));
  await screen.findByText("固定运行图");
  fireEvent.click(screen.getByRole("button", { name: "快照回放" }));
  fireEvent.change(screen.getByLabelText("候选变更 ID（留空复核原版本）"), {
    target: { value: "candidate-a" },
  });
  fireEvent.click(screen.getByRole("button", { name: "执行回放" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("执行暂失败");
  failWrite = false;
  failRead = true;
  fireEvent.click(screen.getByRole("button", { name: "执行回放" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("操作已提交");
  expect(writes[1]).toEqual(writes[0]);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取回放运行" }));
  await screen.findByRole("heading", { name: "运行 replay-run" });
  expect(writes).toHaveLength(2);
  expect(router.state.location.search).toContain(
    "returnTo=%2Fruns%2Fsource-run",
  );
});

it("业务 ID 独立于请求键，空白拒绝且失败重试保留原值", async () => {
  mount();
  fill();
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: " order-001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  expect(await screen.findByText("业务 ID 不能包含首尾空白。")).toBeVisible();
  expect(writes).toHaveLength(0);
  failWrite = true;
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "Order-00001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "提交评估" }));
  await screen.findByRole("alert");
  expect(writes[0].body.business_id).toBe("Order-00001");
  expect(writes[0].body.request_id).not.toBe("Order-00001");
  expect(screen.getByLabelText("业务 ID")).toHaveValue("Order-00001");
});

it("业务 ID 精确筛选显式应用，重置页码并保留类型状态容量及返回来源", async () => {
  const router = mount(
    "/runs?policy_id=policy-a&kind=RULE&status=FAILED&pageSize=50&page=2",
  );
  await screen.findByRole("link", { name: /^运行 / });
  const initialReads = reads.length;
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "Order-001" },
  });
  expect(reads).toHaveLength(initialReads);
  fireEvent.click(screen.getByRole("button", { name: "查询业务 ID" }));
  await waitFor(() =>
    expect(reads).toContain(
      "/runs?offset=0&limit=50&status=FAILED&kind=RULE&policy_id=policy-a&business_id=Order-001",
    ),
  );
  const parameters = new URLSearchParams(router.state.location.search);
  expect(parameters.get("business_id")).toBe("Order-001");
  expect(parameters.has("page")).toBe(false);
  expect(parameters.get("kind")).toBe("RULE");
  expect(parameters.get("pageSize")).toBe("50");
  expect(screen.getByRole("link", { name: /^运行 / })).toHaveAttribute(
    "href",
    expect.stringContaining("business_id%3DOrder-001"),
  );
  fireEvent.change(screen.getByLabelText("业务 ID"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "查询业务 ID" }));
  await waitFor(() =>
    expect(
      new URLSearchParams(router.state.location.search).has("business_id"),
    ).toBe(false),
  );
});

it("历史源缺业务 ID 时回放必填，新编号仅随本次回放提交", async () => {
  sourceBusinessId = null;
  mount("/runs/source-run", true);
  fireEvent.click(await screen.findByRole("tab", { name: "固定策略图" }));
  await screen.findByText("固定运行图");
  fireEvent.click(screen.getByRole("button", { name: "快照回放" }));
  fireEvent.click(screen.getByRole("button", { name: "执行回放" }));
  expect(await screen.findByText("请填写业务 ID。")).toBeVisible();
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "legacy-order-001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "执行回放" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body).toMatchObject({
    source_run_id: "source-run",
    business_id: "legacy-order-001",
  });
});
