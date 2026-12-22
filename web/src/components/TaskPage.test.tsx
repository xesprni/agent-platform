/** 二级任务页保持纯布局，返回由真实路由与安全来源驱动。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { useReturnTo } from "../hooks/useListLocation";
import { TaskPage } from "./TaskPage";

afterEach(cleanup);

function Task() {
  const backTo = useReturnTo("/connections");
  return (
    <TaskPage
      title="新建数据连接"
      backTo={backTo}
      description="配置连接与资源上限。"
      actions={<button>辅助操作</button>}
      footer={
        <>
          <button>取消</button>
          <button>创建连接</button>
        </>
      }
    >
      <label>
        名称
        <input />
      </label>
    </TaskPage>
  );
}

it.each([
  [
    "/connections/new?returnTo=%2Fconnections%3Fpage%3D3%26includeDeleted%3Dtrue%23table",
    "/connections?page=3&includeDeleted=true#table",
  ],
  ["/connections/new", "/connections"],
])("二级页显示标题、表单与页脚，深链%s返回安全目录", async (path, backTo) => {
  const router = createMemoryRouter(
    [
      { path: "/connections/new", element: <Task /> },
      { path: "/connections", element: <h1>数据连接目录</h1> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  expect(
    screen.getByRole("heading", { level: 1, name: "新建数据连接" }),
  ).toBeInTheDocument();
  expect(screen.getByText("配置连接与资源上限。")).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "名称" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "辅助操作" })).toBeInTheDocument();
  expect(
    screen.getByRole("contentinfo", { name: "任务操作" }),
  ).toContainElement(screen.getByRole("button", { name: "创建连接" }));
  const back = screen.getByRole("link", { name: "返回列表" });
  expect(back).toHaveAttribute("href", backTo);
  await userEvent.setup().click(back);
  expect(
    screen.getByRole("heading", { name: "数据连接目录" }),
  ).toBeInTheDocument();
  expect(
    `${router.state.location.pathname}${router.state.location.search}${router.state.location.hash}`,
  ).toBe(backTo);
});
