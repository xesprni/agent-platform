/** 目录分页与二级任务来源；URL 只承载导航状态，不保存表单、正文或凭据。 */
import { useCallback, useContext, useLayoutEffect, useRef } from "react";
import {
  UNSAFE_DataRouterContext,
  useLocation,
  useNavigate,
} from "react-router-dom";

class ListLocationLimits {
  static readonly maxPage = 10_000;
  static readonly maxPathLength = 2_048;
  static readonly internalOrigin = "https://console.internal";
  static readonly fallbackPath = "/";
  static readonly returnParameter = "returnTo";
}

function parsePage(value: string | null): number {
  if (!value || !/^[1-9]\d*$/.test(value)) return 0;
  const page = Number(value);
  return Number.isSafeInteger(page) && page <= ListLocationLimits.maxPage
    ? page - 1
    : 0;
}

/** 页码内部从 0 起、URL 从 1 起；非法或超过 10000 页回到首页。保留其它筛选。 */
export function useListPage(): [number, (page: number) => void] {
  const location = useLocation();
  const navigate = useNavigate();
  const dataRouter = useContext(UNSAFE_DataRouterContext);
  const latestLocation = useRef(location);
  useLayoutEffect(() => {
    latestLocation.current = location;
  }, [location]);
  const setPage = useCallback(
    (page: number) => {
      const valid =
        Number.isSafeInteger(page) &&
        page >= 0 &&
        page < ListLocationLimits.maxPage;
      // useSearchParams 的函数更新仍使用渲染时闭包；同轮筛选导航须读取路由即时状态。
      const current =
        dataRouter?.router.state.location ?? latestLocation.current;
      const next = new URLSearchParams(current.search);
      if (!valid || page === 0) next.delete("page");
      else next.set("page", String(page + 1));
      void navigate({
        pathname: current.pathname,
        search: next.toString(),
        hash: current.hash,
      });
    },
    [dataRouter, navigate],
  );
  return [parsePage(new URLSearchParams(location.search).get("page")), setPage];
}

function hasControlCharacters(value: string): boolean {
  return Array.from(value).some((character) => {
    const code = character.charCodeAt(0);
    return code < 32 || (code >= 127 && code <= 159);
  });
}

function internalPath(value: string | null): string | null {
  if (
    !value ||
    value.length > ListLocationLimits.maxPathLength ||
    value !== value.trim()
  )
    return null;
  try {
    const decoded = decodeURIComponent(value);
    if (
      !value.startsWith("/") ||
      value.startsWith("//") ||
      decoded.startsWith("//") ||
      decoded.includes("\\") ||
      hasControlCharacters(decoded)
    )
      return null;
    const parsed = new URL(value, ListLocationLimits.internalOrigin);
    if (
      parsed.origin !== ListLocationLimits.internalOrigin ||
      parsed.pathname.startsWith("//")
    )
      return null;
    const result = `${parsed.pathname}${parsed.search}${parsed.hash}`;
    return result.length <= ListLocationLimits.maxPathLength ? result : null;
  } catch {
    return null;
  }
}

/** 只返回经过校验的站内路径，保留 query/fragment；无效 fallback 最终落在站内根路径。 */
export function safeReturnTo(value: string | null, fallback: string): string {
  return (
    internalPath(value) ??
    internalPath(fallback) ??
    ListLocationLimits.fallbackPath
  );
}

function routeIdentity(path: string): string {
  const parsed = new URL(path, ListLocationLimits.internalOrigin);
  parsed.searchParams.delete(ListLocationLimits.returnParameter);
  parsed.searchParams.sort();
  return `${parsed.pathname}${parsed.search}`;
}

/** 为站内目标附加安全来源，保留目标 query/fragment；自引用或总长度过大时省略来源。 */
export function withReturnTo(path: string, returnTo: string): string {
  const target = new URL(
    safeReturnTo(path, ListLocationLimits.fallbackPath),
    ListLocationLimits.internalOrigin,
  );
  const source = internalPath(returnTo);
  target.searchParams.delete(ListLocationLimits.returnParameter);
  const targetPath = `${target.pathname}${target.search}${target.hash}`;
  if (!source || routeIdentity(source) === routeIdentity(targetPath))
    return targetPath;
  target.searchParams.set(ListLocationLimits.returnParameter, source);
  const result = `${target.pathname}${target.search}${target.hash}`;
  return result.length <= ListLocationLimits.maxPathLength
    ? result
    : targetPath;
}

/** 读取任务来源；与当前路由自引用时使用安全回退。不会根据浏览器历史猜测来源。 */
export function useReturnTo(fallback: string): string {
  const location = useLocation();
  const source = safeReturnTo(
    new URLSearchParams(location.search).get(
      ListLocationLimits.returnParameter,
    ),
    fallback,
  );
  const current = `${location.pathname}${location.search}`;
  if (routeIdentity(source) !== routeIdentity(current)) return source;
  const safeFallback = safeReturnTo(null, fallback);
  return routeIdentity(safeFallback) !== routeIdentity(current)
    ? safeFallback
    : ListLocationLimits.fallbackPath;
}
