/** 统一传输层：Bearer 身份、取消、错误与响应校验。token 仅存内存，刷新协调由认证模块注入。 */
import { z } from "zod";
import { consoleSessionErrors } from "./generated/accessDefaults";
export class ApiDefaults {
  static readonly baseUrl =
    import.meta.env.VITE_API_BASE_URL || "/admin/platform";
  static readonly pageSize = 25;
  static readonly timeoutMs = 30000;
  static readonly tokenKey = "agent-platform.access-token";
}
/** 单次 HTTP 等待的本地边界，不修改后端运行预算。 */
export class ApiRequestLimits {
  static readonly maxTimeoutMs = 300000;
  /** 组件初始化默认服务端预算为 120 秒，此处再预留 HTTP 响应时间。 */
  static readonly componentInitializationMs = 150000;
}
const errorSchema = z.object({
  error: z.object({ code: z.string(), message: z.string() }),
  trace_id: z.string().optional(),
});
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly traceId?: string,
  ) {
    super(message);
  }
}
/** 成功HTTP响应的正文不可用，写入可能已提交；不能归类为可安全重发的4xx拒绝。 */
export class ResponseContractError extends Error {
  constructor(
    message = "服务端响应不完整，请重试读取；提交类操作请先核对状态。",
  ) {
    super(message);
    this.name = "ResponseContractError";
  }
}
/** 普通请求和流式握手共用错误码及追踪号解析，禁止回显无法识别的响应。 */
export function responseError(status: number, value: unknown): ApiError {
  const parsed = errorSchema.safeParse(value);
  return parsed.success
    ? new ApiError(
        status,
        parsed.data.error.code,
        parsed.data.error.message,
        parsed.data.trace_id,
      )
    : new ApiError(status, "HTTP_ERROR", `请求失败（HTTP ${status}）`);
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  /** 单次等待毫秒数，须为1至ApiRequestLimits.maxTimeoutMs的整数；缺省30秒。 */
  timeoutMs?: number;
  /** 认证入口不带旧身份，也不触发递归刷新。 */
  anonymous?: boolean;
  csrfToken?: string;
}
export class ApiClient {
  private accessToken: string | null = null;
  private generation = 0;
  private identityBoundary = 0;
  private refreshSession?: () => Promise<void>;
  get token(): string | null {
    return this.accessToken;
  }
  get identityGeneration(): number {
    return this.generation;
  }
  setToken(token: string | null, preserveIdentity = false): void {
    if (!preserveIdentity) this.identityBoundary += 1;
    this.accessToken = token;
    this.generation += 1;
    // 清理旧版本遗留，任何存储失败都不影响当前内存身份。
    try {
      sessionStorage.removeItem(ApiDefaults.tokenKey);
    } catch {
      /* 浏览器禁用存储时仍可登录。 */
    }
  }
  setRefreshHandler(handler?: () => Promise<void>): void {
    this.refreshSession = handler;
  }
  /** 仅明确过期的读取可重放一次；写入绝不因刷新自动重发。 */
  async authenticatedFetch(
    path: string,
    init: RequestInit = {},
  ): Promise<Response> {
    const token = this.token;
    const generation = this.generation;
    const boundary = this.identityBoundary;
    let responseGeneration = generation;
    const send = () => {
      if (boundary !== this.identityBoundary)
        throw new DOMException("身份已变化", "AbortError");
      responseGeneration = this.generation;
      const headers = new Headers(init.headers);
      if (this.token) headers.set("Authorization", `Bearer ${this.token}`);
      return fetch(`${ApiDefaults.baseUrl}${path}`, {
        ...init,
        headers,
        credentials: "same-origin",
      });
    };
    let response = await send();
    if (boundary !== this.identityBoundary)
      throw new DOMException("身份已变化", "AbortError");
    if (response.status === 401) {
      const failure = await response
        .clone()
        .json()
        .catch(() => null);
      const parsed = errorSchema.safeParse(failure);
      // 此错误只由已复核会话的二次验证返回，保留表单让用户更正密码或因子。
      const code = parsed.success ? parsed.data.error.code : undefined;
      if (code === consoleSessionErrors.REAUTHENTICATION_FAILED)
        return response;
      if (
        code === consoleSessionErrors.ACCESS_EXPIRED &&
        (init.method ?? "GET") === "GET" &&
        this.refreshSession
      ) {
        if (this.token === token && this.generation === generation) {
          try {
            await this.refreshSession();
          } catch (cause) {
            if (boundary === this.identityBoundary) this.expire();
            throw cause;
          }
        }
        if (boundary !== this.identityBoundary)
          throw new DOMException("身份已变化", "AbortError");
        if (init.signal?.aborted)
          throw new DOMException("请求已取消", "AbortError");
        if (this.token) response = await send();
      }
    }
    // 旧身份迟到401不能清除随后建立的新会话。
    if (
      response.status === 401 &&
      this.generation === responseGeneration &&
      boundary === this.identityBoundary
    )
      this.expire();
    return response;
  }
  expire(): void {
    this.setToken(null);
    window.dispatchEvent(new Event("auth-expired"));
  }
  /** 非成功响应保留业务错误码与 trace，校验失败不转成成功空数据。 */
  async request<T>(
    path: string,
    schema: z.ZodType<T, unknown>,
    options: RequestOptions = {},
  ): Promise<T> {
    const headers = new Headers({ Accept: "application/json" });
    if (options.csrfToken) headers.set("X-CSRF-Token", options.csrfToken);
    if (options.body !== undefined)
      headers.set("Content-Type", "application/json");
    const timeoutMs = options.timeoutMs ?? ApiDefaults.timeoutMs;
    if (
      !Number.isInteger(timeoutMs) ||
      timeoutMs < 1 ||
      timeoutMs > ApiRequestLimits.maxTimeoutMs
    )
      throw new RangeError(
        `请求等待超时须为1至${ApiRequestLimits.maxTimeoutMs}毫秒的整数。`,
      );
    const timeoutSignal = AbortSignal.timeout(timeoutMs);
    const signal = options.signal
      ? AbortSignal.any([options.signal, timeoutSignal])
      : timeoutSignal;
    const init: RequestInit = {
      method: options.method ?? "GET",
      headers,
      body:
        options.body === undefined ? undefined : JSON.stringify(options.body),
      signal,
      credentials: "same-origin",
    };
    const response = options.anonymous
      ? await fetch(`${ApiDefaults.baseUrl}${path}`, init)
      : await this.authenticatedFetch(path, init);
    let value: unknown = null;
    let readable = response.status === 204;
    if (response.status !== 204) {
      try {
        const body = await response.text();
        if (body.trim()) {
          value = JSON.parse(body);
          readable = true;
        }
      } catch {
        // 失败HTTP仍以原状态返回受控错误，不把原始JSON解析异常展示给用户。
      }
    }
    if (!response.ok) throw responseError(response.status, value);
    if (!readable) throw new ResponseContractError();
    const parsed = schema.safeParse(value);
    if (!parsed.success)
      throw new ResponseContractError(
        "服务端响应与接口契约不一致；提交类操作请先核对状态。",
      );
    return parsed.data;
  }
}
export const api = new ApiClient();
export function errorMessage(error: unknown, guidance?: string): string {
  if (error instanceof ApiError)
    return `${guidance ?? error.message}（${error.code}${error.traceId ? ` · ${error.traceId}` : ""}）`;
  if (guidance) return guidance;
  if (error instanceof z.ZodError)
    return "服务端响应与接口契约不一致，请检查版本或联系管理员。";
  if (error instanceof DOMException && error.name === "TimeoutError")
    return "请求超时，请重试读取；提交类操作请先核对状态。";
  if (
    error instanceof TypeError &&
    /fetch|network|load failed/i.test(error.message)
  )
    return "网络连接失败，请检查服务是否可用后重试。";
  return error instanceof Error ? error.message : "发生未知错误，请重试。";
}
