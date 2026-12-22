/** 分页容量必须改变真实受控值并回首页，URL更新不能丢同轮筛选与来源。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import {
  createMemoryRouter,
  RouterProvider,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  PaginationDefaults,
  useListPagination,
  usePagination,
} from "./usePagination";

afterEach(cleanup);

it("局部容量变更原子回到首页，非法值不覆盖有效状态", () => {
  const { result } = renderHook(() => usePagination({ initialPage: 4 }));
  expect(result.current.page).toBe(4);
  expect(result.current.pageSize).toBe(25);
  act(() => result.current.setPageSize(50));
  expect(result.current.page).toBe(0);
  expect(result.current.pageSize).toBe(50);
  act(() => result.current.setPage(3));
  act(() => result.current.setPageSize(999));
  expect(result.current.page).toBe(3);
  expect(result.current.pageSize).toBe(50);
  expect(PaginationDefaults.lastPage(101, 50)).toBe(2);
  expect(PaginationDefaults.lastPage(0, 50)).toBe(0);
});

function UrlPagination() {
  const { page, pageSize, setPage, setPageSize } = useListPagination();
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="页码">{page}</output>
      <output aria-label="容量">{pageSize}</output>
      <output aria-label="地址">
        {location.search}
        {location.hash}
      </output>
      <button onClick={() => setPage(page + 1)}>下一页</button>
      <button
        onClick={() => {
          const next = new URLSearchParams(location.search);
          next.set("status", "FAILED");
          void navigate({ search: next.toString(), hash: location.hash });
          setPageSize(50);
        }}
      >
        筛选并改容量
      </button>
      <button onClick={() => setPageSize(25)}>默认容量</button>
    </>
  );
}

it("目录容量改动清page但保留即时筛选、来源与hash", async () => {
  const router = createMemoryRouter(
    [{ path: "/runs", element: <UrlPagination /> }],
    {
      initialEntries: [
        "/runs?page=3&pageSize=10&status=SUCCEEDED&returnTo=%2Fagents#table",
      ],
    },
  );
  render(<RouterProvider router={router} />);
  expect(screen.getByLabelText("页码")).toHaveTextContent("2");
  expect(screen.getByLabelText("容量")).toHaveTextContent("10");
  fireEvent.click(screen.getByRole("button", { name: "筛选并改容量" }));
  expect(screen.getByLabelText("页码")).toHaveTextContent("0");
  expect(screen.getByLabelText("容量")).toHaveTextContent("50");
  expect(router.state.location.search).toContain("status=FAILED");
  expect(router.state.location.search).toContain("returnTo=%2Fagents");
  expect(router.state.location.search).not.toContain("page=");
  expect(router.state.location.hash).toBe("#table");
  fireEvent.click(screen.getByRole("button", { name: "默认容量" }));
  expect(router.state.location.search).not.toContain("pageSize");
});

it.each([
  "page=-1&pageSize=999",
  "page=10001&pageSize=abc",
  "page=1.5&pageSize=-5",
])("非法地址回默认：%s", (search) => {
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: "/runs", element: <UrlPagination /> }],
        { initialEntries: [`/runs?${search}`] },
      )}
    />,
  );
  expect(screen.getByLabelText("页码")).toHaveTextContent("0");
  expect(screen.getByLabelText("容量")).toHaveTextContent("25");
});
