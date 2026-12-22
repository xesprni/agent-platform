/** 真实数据路由验证草稿保护；覆盖用户点击、命令导航及浏览器历史语义。 */
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  Link,
  RouterProvider,
  useNavigate,
  useParams,
  type BlockerFunction,
} from "react-router-dom";
import { UnsavedChangesGuard } from "./UnsavedChangesGuard";

function EditorRoute() {
  const { id = "" } = useParams();
  return <Draft key={id} id={id} />;
}
function Draft({
  id,
  shouldBlockNavigation,
}: {
  id: string;
  shouldBlockNavigation?: BlockerFunction;
}) {
  const [name, setName] = useState("");
  const navigate = useNavigate();
  return (
    <>
      <h1>编辑 {id}</h1>
      <input
        aria-label="草稿名称"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <Link to="/after">离开链接</Link>
      <Link to="/edit/b">另一个配置</Link>
      <Link to="#details">页内锚点</Link>
      <Link to="?view=preview">保留编辑器的视图</Link>
      <button onClick={() => navigate("/after", { replace: true })}>
        替换导航
      </button>
      <button onClick={() => setName("")}>保存模拟</button>
      <UnsavedChangesGuard
        dirty={name !== ""}
        resourceKey={id}
        resourceName={`配置 ${id}`}
        shouldBlockNavigation={shouldBlockNavigation}
      />
    </>
  );
}
function mount() {
  const router = createMemoryRouter(
    [
      { path: "/edit/:id", element: <EditorRoute /> },
      { path: "/before", element: <h1>之前页面</h1> },
      { path: "/after", element: <h1>之后页面</h1> },
    ],
    { initialEntries: ["/before", "/edit/a", "/after"], initialIndex: 1 },
  );
  render(<RouterProvider router={router} />);
  return { router, user: userEvent.setup() };
}
afterEach(cleanup);

it("无修改直接跳转，保存后也不再阻塞", async () => {
  const { user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "编辑内容");
  await user.click(screen.getByRole("button", { name: "保存模拟" }));
  await user.click(screen.getByRole("link", { name: "离开链接" }));
  expect(screen.getByRole("heading", { name: "之后页面" })).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

it("取消保留草稿、路由和焦点，随后确认只前进一次", async () => {
  const { router, user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "尚未保存");
  const link = screen.getByRole("link", { name: "离开链接" });
  await user.click(link);
  expect(screen.getByRole("button", { name: "继续编辑" })).toHaveFocus();
  expect(screen.getByRole("alertdialog")).toHaveTextContent("/after");
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(link).toHaveFocus();
  expect(screen.getByLabelText("草稿名称")).toHaveValue("尚未保存");
  expect(router.state.location.pathname).toBe("/edit/a");
  await user.click(link);
  await user.dblClick(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(screen.getByRole("heading", { name: "之后页面" })).toBeInTheDocument();
  await act(() => router.navigate(-1));
  expect(router.state.location.pathname).toBe("/edit/a");
  expect(screen.getByLabelText("草稿名称")).toHaveValue("");
});

it("同一详情组件切换对象前保护原草稿", async () => {
  const { router, user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "属于a");
  await user.click(screen.getByRole("link", { name: "另一个配置" }));
  await user.keyboard("{Escape}");
  expect(router.state.location.pathname).toBe("/edit/a");
  expect(screen.getByLabelText("草稿名称")).toHaveValue("属于a");
  await user.click(screen.getByRole("link", { name: "另一个配置" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(screen.getByRole("heading", { name: "编辑 b" })).toBeInTheDocument();
  expect(screen.getByLabelText("草稿名称")).toHaveValue("");
});

it.each([-1, 1])(
  "浏览器历史方向 %s 可取消或继续，保留POP语义",
  async (delta) => {
    const { router, user } = mount();
    await user.type(screen.getByLabelText("草稿名称"), "历史导航草稿");
    await act(() => router.navigate(delta));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(router.state.location.pathname).toBe("/edit/a");
    expect(screen.getByLabelText("草稿名称")).toHaveValue("历史导航草稿");
    await act(() => router.navigate(delta));
    await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
    expect(router.state.location.pathname).toBe(
      delta < 0 ? "/before" : "/after",
    );
    expect(router.state.historyAction).toBe("POP");
  },
);

it("命令导航确认后保留replace，不追加历史", async () => {
  const { router, user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "修改");
  await user.click(screen.getByRole("button", { name: "替换导航" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(router.state.historyAction).toBe("REPLACE");
  await act(() => router.navigate(-1));
  expect(router.state.location.pathname).toBe("/before");
});

it("确认期间目的地变化使整次离开作废，不把旧确认用于新目标", async () => {
  const { router, user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "保留原修改");
  await user.click(screen.getByRole("link", { name: "离开链接" }));
  await act(() => router.navigate("/edit/b"));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(router.state.location.pathname).toBe("/edit/a");
  expect(screen.getByLabelText("草稿名称")).toHaveValue("保留原修改");
  await user.click(screen.getByRole("link", { name: "另一个配置" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("/edit/b");
});

it("同页锚点不丢草稿，也不要求确认", async () => {
  const { router, user } = mount();
  await user.type(screen.getByLabelText("草稿名称"), "保留");
  await user.click(screen.getByRole("link", { name: "页内锚点" }));
  expect(router.state.location.hash).toBe("#details");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.getByLabelText("草稿名称")).toHaveValue("保留");
});

it("可选判定放行保留编辑器的query导航，跨对象及历史离页仍保护", async () => {
  const router = createMemoryRouter(
    [
      {
        path: "/edit/:id",
        element: (
          <Draft
            id="a"
            shouldBlockNavigation={({ currentLocation, nextLocation }) =>
              currentLocation.pathname !== nextLocation.pathname
            }
          />
        ),
      },
      { path: "/before", element: <h1>之前页面</h1> },
    ],
    { initialEntries: ["/before", "/edit/a"], initialIndex: 1 },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("草稿名称"), "保持原稿");
  await user.click(screen.getByRole("link", { name: "保留编辑器的视图" }));
  expect(router.state.location.search).toBe("?view=preview");
  expect(screen.getByLabelText("草稿名称")).toHaveValue("保持原稿");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "另一个配置" }));
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(router.state.location.pathname).toBe("/edit/a");
  await act(() => router.navigate(-2));
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("草稿名称")).toHaveValue("保持原稿");
  await act(() => router.navigate(-2));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(router.state.location.pathname).toBe("/before");
  expect(router.state.historyAction).toBe("POP");
});
