/** 创建与目录采用真实表单/路由；API 替身只验证前端取消、重试与来源契约。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  createMemoryRouter,
  RouterProvider,
  useLocation,
  useParams,
} from "react-router-dom";
import { PolicyCreatePage } from "./PolicyCreatePage";
import { PolicyList } from "./PolicyList";
import { policyApi } from "./api";
import { chooseSelect } from "../../test-support/select";
const auth = vi.hoisted(() => ({
  allowed: true,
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
        () => `${auth.id}:${auth.allowed}`,
      );
      return {
        user: { tenant_id: "tenant", id: identity },
        can: () => auth.allowed,
      };
    },
  };
});
const policy = {
  id: "new-policy",
  name: "授信策略",
  scenario: "credit",
  active_version: null,
};
function Destination() {
  const { id } = useParams();
  const location = useLocation();
  return (
    <>
      <h1>策略 {id}</h1>
      <span>{location.search}</span>
    </>
  );
}
function mount(path = "/policies/new?returnTo=%2Fpolicies%3Fpage%3D3") {
  const router = createMemoryRouter(
    [
      { path: "/policies", element: <PolicyList /> },
      { path: "/policies/new", element: <PolicyCreatePage /> },
      { path: "/policies/:id", element: <Destination /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
async function fill() {
  fireEvent.change(screen.getByLabelText("流程名称"), {
    target: { value: "授信策略" },
  });
  await chooseSelect("归属业务", "credit");
}

it("创建必须选择业务域，缺少归属时不受理提交", async () => {
  const create = vi.spyOn(policyApi, "create");
  mount();
  fireEvent.change(screen.getByLabelText("流程名称"), {target: {value: "客服问答"}});
  fireEvent.click(screen.getByRole("button", {name: "创建 Workflow"}));
  expect(create).not.toHaveBeenCalled();
  expect(screen.getByRole("combobox", {name:"归属业务"})).toHaveAttribute("aria-invalid","true");
});

it("隐藏章节中的无效检查参数会切回发布检查并展开定位，固定提交入口不绕过表单校验", async () => {
  const create = vi.spyOn(policyApi, "create");
  mount();
  await fill();
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  const samples = screen.getByLabelText("历史最少样本数");
  fireEvent.change(samples, { target: { value: "0" } });
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  fireEvent.click(screen.getByRole("tab", { name: "基本信息" }));
  fireEvent.click(screen.getByRole("button", { name: "创建 Workflow" }));
  await waitFor(() => expect(samples).toBeVisible());
  expect(screen.getByRole("tab", { name: "发布检查" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(create).not.toHaveBeenCalled();
});
beforeEach(() => {
  auth.allowed = true;
  auth.id = "user-a";
  vi.spyOn(policyApi, "list").mockResolvedValue({ items: [policy], total: 60 });
  vi.spyOn(policyApi, "detail").mockResolvedValue(policy);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("流程名称直达工作台，删除确认使用可空生效指针CAS", async () => {
  const remove = vi
    .spyOn(policyApi, "remove")
    .mockResolvedValue({ ...policy, deleted_at: "2026-10-27T11:00:00Z" });
  mount("/policies?page=2");
  const name = await screen.findByRole("link", { name: "授信策略" });
  expect(name).toHaveAttribute(
    "href",
    expect.stringContaining("/policies/new-policy"),
  );
  expect(
    screen.queryByRole("link", { name: "进入工作台" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "删除策略 授信策略" }));
  expect(remove).not.toHaveBeenCalled();
  expect(screen.getByRole("alertdialog")).toHaveTextContent("未发布");
  fireEvent.change(screen.getByLabelText("删除原因"), {
    target: { value: "已核实停止新评估" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(remove).toHaveBeenCalledExactlyOnceWith("new-policy", {
    expected_active_version: null,
    reason: "已核实停止新评估",
  });
});

it("删除后的刷新错误只在确认单报，关闭后新分页错误仍Toast可见", async () => {
  vi.spyOn(policyApi, "remove").mockResolvedValue({
    ...policy,
    deleted_at: "2026-10-27T11:00:00Z",
  });
  mount("/policies");
  await screen.findByRole("link", { name: "授信策略" });
  vi.mocked(policyApi.list).mockRejectedValueOnce(new Error("动作读取暂失败"));
  fireEvent.click(screen.getByRole("button", { name: "删除策略 授信策略" }));
  fireEvent.change(screen.getByLabelText("删除原因"), {
    target: { value: "已核实不再使用" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  vi.mocked(policyApi.list).mockRejectedValueOnce(new Error("新分页读取失败"));
  await chooseSelect("每页条数", "50 条/页");
  expect(await screen.findByRole("alert")).toHaveTextContent("新分页读取失败");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
});
it("目录不挂创建表单，URL 页码及新建来源可恢复，取消零写入", async () => {
  const create = vi.spyOn(policyApi, "create");
  const router = mount("/policies?page=3");
  await screen.findByText("授信策略");
  expect(policyApi.list).toHaveBeenCalledWith(
    { page: 2, pageSize: 25 },
    expect.any(AbortSignal),
  );
  expect(
    screen.queryByRole("button", { name: "创建 Workflow" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "新建 Workflow" }));
  expect(
    screen.getByRole("heading", { name: "新建 Workflow" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "取消" }));
  await waitFor(() => expect(router.state.location.search).toBe("?page=3"));
  expect(create).not.toHaveBeenCalled();
});
it("折叠的未应用固定样例 JSON 仍保护返回；继续保留原文本，确认离开零写入", async () => {
  const create = vi.spyOn(policyApi, "create");
  const router = mount();
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  const input = screen.getByLabelText(
    "固定样例（{samples:[{id,inputs,expected_result}]}）",
  );
  fireEvent.change(input, { target: { value: "{pending" } });
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  expect(input).not.toBeVisible();
  expect(screen.getByRole("button", { name: "创建 Workflow" })).toBeDisabled();
  fireEvent.click(screen.getByRole("link", { name: "返回列表" }));
  fireEvent.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "继续编辑",
    }),
  );
  expect(input).not.toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  expect(input).toHaveValue("{pending");
  fireEvent.click(screen.getByRole("link", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await waitFor(() => expect(router.state.location.pathname).toBe("/policies"));
  expect(create).not.toHaveBeenCalled();
});
it("失败保留输入，创建时检查要求与正文同一次提交，成功跳真实对象", async () => {
  const create = vi
    .spyOn(policyApi, "create")
    .mockRejectedValueOnce(new Error("版本冲突"))
    .mockResolvedValue(policy);
  const router = mount();
  await fill();
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  fireEvent.click(screen.getByLabelText("必须提供历史快照回放"));
  fireEvent.click(screen.getByRole("button", { name: "创建 Workflow" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("版本冲突");
  expect(screen.getByLabelText("流程名称")).toHaveValue("授信策略");
  fireEvent.click(screen.getByRole("button", { name: "创建 Workflow" }));
  await screen.findByRole("heading", { name: "策略 new-policy" });
  expect(create.mock.lastCall?.[0]).not.toHaveProperty("scenario");
  expect(create).toHaveBeenLastCalledWith(
    expect.objectContaining({
      name: "授信策略",
      business_domain: "credit",
      check_requirements: expect.objectContaining({
        historical_replay_required: true,
      }),
    }),
  );
  expect(router.state.location.search).toContain(
    "returnTo=%2Fpolicies%3Fpage%3D3",
  );
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});
it("API 已创建但读取失败只重读；同步双击不重复创建", async () => {
  const create = vi.spyOn(policyApi, "create").mockResolvedValue(policy);
  vi.mocked(policyApi.detail)
    .mockRejectedValueOnce(new Error("读取暂不可用"))
    .mockResolvedValue(policy);
  mount();
  await fill();
  const submit = screen.getByRole("button", { name: "创建 Workflow" });
  fireEvent.click(submit);
  fireEvent.click(submit);
  expect(await screen.findByRole("alert")).toHaveTextContent("操作已提交");
  expect(create).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "重新读取策略" }));
  await screen.findByRole("heading", { name: "策略 new-policy" });
  expect(create).toHaveBeenCalledTimes(1);
});
it("身份变化作废旧完成，深链无权限显示可返回状态", async () => {
  let resolve: (value: typeof policy) => void = () => undefined;
  vi.spyOn(policyApi, "create").mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  const router = mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "创建 Workflow" }));
  act(() => {
    auth.id = "user-b";
    auth.allowed = false;
    auth.listeners.forEach((listener) => listener());
  });
  expect(await screen.findByText(/当前账号无策略编辑权限/)).toBeInTheDocument();
  await act(async () => resolve(policy));
  expect(router.state.location.pathname).toBe("/policies/new");
  expect(
    screen.queryByRole("button", { name: "创建 Workflow" }),
  ).not.toBeInTheDocument();
});

it("样例领域校验拒绝后仍保留原文，编辑普通字段不会解除保护", async () => {
  const create = vi.spyOn(policyApi, "create");
  mount();
  await fill();
  fireEvent.click(screen.getByRole("tab", { name: "发布检查" }));
  fireEvent.click(screen.getByText("发布检查要求（创建后固定）"));
  fireEvent.change(
    screen.getByLabelText(
      "固定样例（{samples:[{id,inputs,expected_result}]}）",
    ),
    { target: { value: '{"samples": 1}' } },
  );
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /expected array, received number/i,
  );
  fireEvent.change(screen.getByLabelText("流程说明"), {
    target: { value: "校验失败后继续编辑说明" },
  });
  expect(
    screen.getByRole("textbox", {
      name: "固定样例（{samples:[{id,inputs,expected_result}]}）",
    }),
  ).toHaveValue('{"samples": 1}');
  expect(screen.getByRole("button", { name: "创建 Workflow" })).toBeDisabled();
  fireEvent.click(screen.getByRole("link", { name: "取消" }));
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  expect(create).not.toHaveBeenCalled();
});
