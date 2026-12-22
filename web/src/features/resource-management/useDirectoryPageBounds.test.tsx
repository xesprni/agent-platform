/** 末页收缩只接受已完成的权威总量，不能用加载中的旧筛选结果。 */
import { expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { useDirectoryPageBounds } from "./useDirectoryPageBounds";

it("删除最后一行后收缩到真实末页，空目录回第0页", () => {
  const setPage = vi.fn();
  const props = {
    page: 2,
    pageSize: 25,
    total: 50,
    loading: false,
    error: "",
    setPage,
  };
  const view = renderHook((value) => useDirectoryPageBounds(value), {
    initialProps: props,
  });
  expect(setPage).toHaveBeenCalledExactlyOnceWith(1);
  view.rerender({ ...props, total: 0 });
  expect(setPage).toHaveBeenLastCalledWith(0);
});

it("请求在途或失败时不拿旧total重写新筛选页码", () => {
  const setPage = vi.fn();
  const props = {
    page: 2,
    pageSize: 25,
    total: 0,
    loading: true,
    error: "",
    setPage,
  };
  const view = renderHook((value) => useDirectoryPageBounds(value), {
    initialProps: props,
  });
  view.rerender({ ...props, loading: false, error: "刷新失败" });
  expect(setPage).not.toHaveBeenCalled();
  view.rerender({ ...props, total: 80, loading: false });
  expect(setPage).not.toHaveBeenCalled();
});
