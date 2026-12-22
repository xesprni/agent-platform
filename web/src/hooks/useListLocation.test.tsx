/** 使用真实路由验证来源安全、目录恢复和分页；不包含业务请求或本地草稿。 */
import { afterEach, describe, expect, it } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  Link,
  RouterProvider,
  useLocation,
  useSearchParams,
} from "react-router-dom";
import {
  safeReturnTo,
  useListPage,
  useReturnTo,
  withReturnTo,
} from "./useListLocation";

afterEach(cleanup);

describe("safeReturnTo", () => {
  it.each([
    "https://evil.example/agents",
    "http://evil.example",
    "//evil.example/agents",
    "javascript:alert(1)",
    "\\\\evil.example",
    "/\\evil.example",
    "/%5Cevil.example",
    "/%2Fevil.example",
    "/a\nb",
    "/a%0Db",
    "/a%7fb",
    " /agents",
    "/agents ",
    "/%",
    "/agents?bad=%GG",
    "/a/..//evil.example",
    "a/agents",
    "#local",
    "?page=1",
    "/" + "a".repeat(2048),
  ])("拒绝外部、控制字符与异常来源 %s", (source) => {
    expect(safeReturnTo(source, "/agents?page=2")).toBe("/agents?page=2");
  });

  it("保留内部路径的筛选与fragment，并校验fallback", () => {
    expect(
      safeReturnTo(
        "/connections?page=3&includeDeleted=true#table",
        "/connections",
      ),
    ).toBe("/connections?page=3&includeDeleted=true#table");
    expect(safeReturnTo(null, "/agents")).toBe("/agents");
    expect(safeReturnTo(null, "//evil.example")).toBe("/");
    expect(safeReturnTo("/agents", "//evil.example")).toBe("/agents");
  });
});

describe("withReturnTo", () => {
  it("保留目标已有query和fragment，将完整来源编码为单个参数", () => {
    const path = withReturnTo(
      "/agents/agent-a/edit?tab=skills#body",
      "/agents?page=4&status=active#table",
    );
    const parsed = new URL(path, "https://test.internal");
    expect(parsed.pathname).toBe("/agents/agent-a/edit");
    expect(parsed.searchParams.get("tab")).toBe("skills");
    expect(parsed.searchParams.get("returnTo")).toBe(
      "/agents?page=4&status=active#table",
    );
    expect(parsed.hash).toBe("#body");
  });

  it("省略无效来源、自引用和编码后过大的来源，不丢目标上下文", () => {
    expect(withReturnTo("/agents/new?tab=base#name", "//evil.example")).toBe(
      "/agents/new?tab=base#name",
    );
    expect(
      withReturnTo("/agents/new?tab=base#name", "/agents/new?tab=base#other"),
    ).toBe("/agents/new?tab=base#name");
    expect(
      withReturnTo(
        "/agents/new?b=2&a=1",
        "/agents/new?a=1&b=2&returnTo=%2Fagents",
      ),
    ).toBe("/agents/new?b=2&a=1");
    expect(
      withReturnTo(
        "/agents/new?tab=base#name",
        "/agents?filter=" + "中".repeat(600),
      ),
    ).toBe("/agents/new?tab=base#name");
    expect(withReturnTo("//evil.example", "/agents")).toBe(
      "/?returnTo=%2Fagents",
    );
  });
});

function ListRoute() {
  const [page, setPage] = useListPage();
  const [search, setSearch] = useSearchParams();
  const location = useLocation();
  return (
    <>
      <output aria-label="页码">{page}</output>
      <output aria-label="筛选">{search.get("status")}</output>
      <button onClick={() => setPage(page + 1)}>下一页</button>
      <button onClick={() => setPage(0)}>首页</button>
      <button
        onClick={() =>
          setSearch({ status: "active", includeDeleted: "true", page: "2" })
        }
      >
        更新筛选
      </button>
      <Link
        to={withReturnTo(
          "/agents/new",
          `${location.pathname}${location.search}${location.hash}`,
        )}
      >
        新建
      </Link>
    </>
  );
}

function TaskRoute() {
  const backTo = useReturnTo("/agents");
  return <Link to={backTo}>返回来源</Link>;
}

function mount(path = "/agents?page=3&status=paused&includeDeleted=true") {
  const router = createMemoryRouter(
    [
      { path: "/agents", element: <ListRoute /> },
      { path: "/agents/new", element: <TaskRoute /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return { router, user: userEvent.setup() };
}

it("页码按URL恢复，返回及历史前进后退保留现有筛选", async () => {
  const { router, user } = mount();
  expect(screen.getByLabelText("页码")).toHaveTextContent("2");
  await user.click(screen.getByRole("link", { name: "新建" }));
  expect(router.state.location.pathname).toBe("/agents/new");
  await user.click(screen.getByRole("link", { name: "返回来源" }));
  expect(screen.getByLabelText("页码")).toHaveTextContent("2");
  expect(router.state.location.search).toBe(
    "?page=3&status=paused&includeDeleted=true",
  );
  await user.click(screen.getByRole("button", { name: "下一页" }));
  expect(new URLSearchParams(router.state.location.search).get("page")).toBe(
    "4",
  );
  await act(() => router.navigate(-1));
  expect(screen.getByLabelText("页码")).toHaveTextContent("2");
  await act(() => router.navigate(1));
  expect(screen.getByLabelText("页码")).toHaveTextContent("3");
});

it("分页setter使用当前筛选，首页只删除page参数", async () => {
  const { router, user } = mount();
  await user.click(screen.getByRole("button", { name: "更新筛选" }));
  await user.click(screen.getByRole("button", { name: "下一页" }));
  let query = new URLSearchParams(router.state.location.search);
  expect(query.get("status")).toBe("active");
  expect(query.get("includeDeleted")).toBe("true");
  expect(query.get("page")).toBe("3");
  await user.click(screen.getByRole("button", { name: "首页" }));
  query = new URLSearchParams(router.state.location.search);
  expect(query.has("page")).toBe(false);
  expect(query.get("status")).toBe("active");
  expect(query.get("includeDeleted")).toBe("true");
});

it.each([
  "0",
  "-1",
  "1.5",
  "1e2",
  "Infinity",
  "abc",
  "10001",
  "99999999999999999999",
  "01",
  "",
  "%20",
])("非法或过大URL页码%s回到首页", (page) => {
  mount(`/agents?page=${page}`);
  expect(screen.getByLabelText("页码")).toHaveTextContent("0");
});

it.each([
  "/agents/new",
  "/agents/new?returnTo=https%3A%2F%2Fevil.example",
  "/agents/new?returnTo=%2Fagents%2Fnew%23heading",
])("直接深链与非法/自引用来源可安全返回 %s", (path) => {
  mount(path);
  expect(screen.getByRole("link", { name: "返回来源" })).toHaveAttribute(
    "href",
    "/agents",
  );
});

it("旧setter在筛选路由更新后仍使用最新参数，并限制传入页码", async () => {
  let savedSetter: ((page: number) => void) | undefined;
  function Route() {
    const [, setPage] = useListPage();
    savedSetter ??= setPage;
    return null;
  }
  const router = createMemoryRouter([{ path: "/agents", element: <Route /> }], {
    initialEntries: ["/agents?status=old"],
  });
  render(<RouterProvider router={router} />);
  await act(() => router.navigate("/agents?status=new&includeDeleted=true"));
  await act(() => savedSetter?.(4));
  expect(router.state.location.search).toContain("status=new");
  expect(router.state.location.search).toContain("includeDeleted=true");
  expect(router.state.location.search).toContain("page=5");
  for (const page of [-1, 1.5, Number.NaN, Number.POSITIVE_INFINITY, 10000]) {
    await act(() => savedSetter?.(page));
    expect(new URLSearchParams(router.state.location.search).has("page")).toBe(
      false,
    );
    expect(router.state.location.search).toContain("status=new");
  }
});

it("同一轮路由筛选更新与分页仍保留即时筛选和fragment", async () => {
  let setPage: ((page: number) => void) | undefined;
  function Route() {
    [, setPage] = useListPage();
    return null;
  }
  const router = createMemoryRouter([{ path: "/agents", element: <Route /> }], {
    initialEntries: ["/agents?status=old"],
  });
  render(<RouterProvider router={router} />);
  await act(async () => {
    void router.navigate("/agents?status=new&includeDeleted=true#table");
    setPage?.(3);
  });
  const query = new URLSearchParams(router.state.location.search);
  expect(query.get("status")).toBe("new");
  expect(query.get("includeDeleted")).toBe("true");
  expect(query.get("page")).toBe("4");
  expect(router.state.location.hash).toBe("#table");
});
