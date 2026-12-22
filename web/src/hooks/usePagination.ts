/** 分页状态与URL适配；页容量变化和页码归零始终作为同一个状态更新。 */
import {
  useCallback,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  UNSAFE_DataRouterContext,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { ApiDefaults } from "../api/client";

export class PaginationDefaults {
  static readonly pageSizeOptions: readonly number[] = [10, 25, 50, 100];
  static readonly maxPage = 10_000;
  static lastPage(total: number, pageSize: number): number {
    return Math.max(0, Math.ceil(Math.max(0, total) / pageSize) - 1);
  }
}

export interface PaginationState {
  page: number;
  setPage: (page: number) => void;
  pageSize: number;
  setPageSize: (pageSize: number) => void;
  pageSizeOptions: readonly number[];
}
export interface PaginationOptions {
  initialPage?: number;
  initialPageSize?: number;
  pageSizeOptions?: readonly number[];
}
export interface ListPaginationOptions {
  defaultPageSize?: number;
  pageSizeOptions?: readonly number[];
}

function validPage(page: number): number {
  return Number.isSafeInteger(page) &&
    page >= 0 &&
    page < PaginationDefaults.maxPage
    ? page
    : 0;
}
function validPageSize(
  value: number,
  choices: readonly number[],
  fallback: number,
): number {
  return Number.isSafeInteger(value) && choices.includes(value)
    ? value
    : fallback;
}

/** 局部列表各自持有容量，不影响同一表单的其它资源选择器。 */
export function usePagination({
  initialPage = 0,
  initialPageSize = ApiDefaults.pageSize,
  pageSizeOptions = PaginationDefaults.pageSizeOptions,
}: PaginationOptions = {}): PaginationState {
  const fallback = pageSizeOptions.includes(initialPageSize)
    ? initialPageSize
    : (pageSizeOptions[0] ?? ApiDefaults.pageSize);
  const [state, setState] = useState(() => ({
    page: validPage(initialPage),
    pageSize: fallback,
  }));
  const setPage = useCallback(
    (page: number) =>
      setState((current) => ({ ...current, page: validPage(page) })),
    [],
  );
  const setPageSize = useCallback(
    (size: number) => {
      if (!pageSizeOptions.includes(size) || !Number.isSafeInteger(size))
        return;
      setState((current) =>
        size === current.pageSize ? current : { page: 0, pageSize: size },
      );
    },
    [pageSizeOptions],
  );
  return { ...state, setPage, setPageSize, pageSizeOptions };
}

/** URL分页沿用即时路由状态，避免同轮筛选更新被旧search闭包覆盖。 */
export function useListPagination({
  defaultPageSize = ApiDefaults.pageSize,
  pageSizeOptions = PaginationDefaults.pageSizeOptions,
}: ListPaginationOptions = {}): PaginationState {
  const location = useLocation();
  const navigate = useNavigate();
  const dataRouter = useContext(UNSAFE_DataRouterContext);
  const latestLocation = useRef(location);
  useLayoutEffect(() => {
    latestLocation.current = location;
  }, [location]);
  const fallback = pageSizeOptions.includes(defaultPageSize)
    ? defaultPageSize
    : (pageSizeOptions[0] ?? ApiDefaults.pageSize);
  const parameters = new URLSearchParams(location.search);
  const rawPage = parameters.get("page");
  const page =
    rawPage && /^[1-9]\d*$/.test(rawPage) ? validPage(Number(rawPage) - 1) : 0;
  const rawSize = parameters.get("pageSize");
  const pageSize =
    rawSize && /^\d+$/.test(rawSize)
      ? validPageSize(Number(rawSize), pageSizeOptions, fallback)
      : fallback;
  const changeLocation = useCallback(
    (update: (next: URLSearchParams) => void) => {
      const current =
        dataRouter?.router.state.location ?? latestLocation.current;
      const next = new URLSearchParams(current.search);
      update(next);
      void navigate({
        pathname: current.pathname,
        search: next.toString(),
        hash: current.hash,
      });
    },
    [dataRouter, navigate],
  );
  const setPage = useCallback(
    (nextPage: number) => {
      changeLocation((next) => {
        const nextValue = validPage(nextPage);
        if (nextValue === 0) next.delete("page");
        else next.set("page", String(nextValue + 1));
      });
    },
    [changeLocation],
  );
  const setPageSize = useCallback(
    (size: number) => {
      if (!Number.isSafeInteger(size) || !pageSizeOptions.includes(size))
        return;
      changeLocation((next) => {
        next.delete("page");
        if (size === fallback) next.delete("pageSize");
        else next.set("pageSize", String(size));
      });
    },
    [changeLocation, fallback, pageSizeOptions],
  );
  return { page, setPage, pageSize, setPageSize, pageSizeOptions };
}
