/** 调试偏好只控制显示。状态切换不重建业务组件或授予服务端权限。 */
import {
  createContext,
  useContext,
  useState,
  useEffect,
  useRef,
  useCallback,
  type ReactNode,
} from "react";
import { Copy, Check } from "lucide-react";
import { IconButton } from "./Button";

class DebugPreference {
  static readonly key = "agent-platform.debug-mode";
  static readonly owner = "agent-platform.debug-owner";
  static read() {
    try {
      return localStorage.getItem(this.key) === "true";
    } catch {
      return false;
    }
  }
}
const DebugContext = createContext<{
  enabled: boolean;
  setEnabled: (value: boolean) => void;
  bindAccount: (value: string | null) => void;
}>({
  enabled: false,
  setEnabled: () => {},
  bindAccount: () => {},
});
export function DebugModeProvider({
  children,
  initial,
}: {
  children: ReactNode;
  initial?: boolean;
}) {
  const [enabled, change] = useState(() => initial ?? DebugPreference.read());
  const account = useRef<string | null>(null);
  // 身份更新和调试偏好同批生效，刷新同一账号时继续使用已有偏好。
  const bindAccount = useCallback((owner: string | null) => {
    const previous = account.current;
    account.current = owner;
    try {
      if (
        owner === null ||
        (previous !== null && previous !== owner) ||
        (localStorage.getItem(DebugPreference.key) === "true" &&
          localStorage.getItem(DebugPreference.owner) !== owner)
      ) {
        change(false);
        localStorage.removeItem(DebugPreference.key);
        localStorage.removeItem(DebugPreference.owner);
      }
    } catch {
      if (owner === null || previous !== owner) change(false);
    }
  }, []);
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (
        event.key !== null &&
        event.key !== DebugPreference.key &&
        event.key !== DebugPreference.owner
      )
        return;
      try {
        const matching =
          account.current !== null &&
          account.current === localStorage.getItem(DebugPreference.owner);
        change(matching && event.key !== null && DebugPreference.read());
      } catch {
        change(false);
      }
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  const setEnabled = (value: boolean) => {
    change(value);
    try {
      if (value && account.current)
        localStorage.setItem(DebugPreference.owner, account.current);
      localStorage.setItem(DebugPreference.key, String(value));
      if (!value) localStorage.removeItem(DebugPreference.owner);
    } catch {
      /* 隐私窗口仅保留本次会话状态。 */
    }
  };
  return (
    <DebugContext.Provider value={{ enabled, setEnabled, bindAccount }}>
      {children}
    </DebugContext.Provider>
  );
}
export function useDebugMode() {
  return useContext(DebugContext);
}
export function DebugOnly({ children }: { children: ReactNode }) {
  return useDebugMode().enabled ? <>{children}</> : null;
}

/** 保留业务编号。内部标识仅显示尾号，避免在表格中混淆多条记录。 */
export function Reference({ value }: { value: string }) {
  const { enabled } = useDebugMode();
  if (enabled) return <>{value}</>;
  return <>{shortReference(value)}</>;
}
export function shortReference(value: string) {
  return value.replace(
    /\b(?:[0-9a-f]{32,64}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b/gi,
    (id) => "…" + id.slice(-6),
  );
}

// 单词只匹配已知错误码，避免误删时间口径（UTC）等业务术语。
const diagnosticCode =
  /\b(?:HTTP[ _]\d{3}|FORBIDDEN|UNAUTHENTICATED|CANCELLED|CANCELED|CONFLICT|UNAUTHORIZED|UNAVAILABLE|ABORTED|UNIMPLEMENTED|INTERNAL|UNKNOWN|[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)\b/g;

const parenthesizedCode = new RegExp(`[（(]${diagnosticCode.source}[）)]`, "g");

/** 只清理展示文本。协议字段、路由、业务草稿与 API 错误对象保持原值。 */
export function publicText(text: string) {
  return text
    .replace(/（[A-Z][A-Z0-9_]* · [^）]+）/g, "")
    .replace(parenthesizedCode, "")
    .replace(/(?:trace[_ ]?id|追踪号|关联标识)\s*[:：=]\s*[^\s，。；）]+/gi, "")
    .replace(
      /\b(?:sha256:)?(?:[0-9a-f]{32,64}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b/gi,
      "…",
    )
    .replace(diagnosticCode, "操作未完成")
    .replace(/（\s*）/g, "")
    .trim();
}
export function DiagnosticText({ value }: { value: string }) {
  const { enabled } = useDebugMode();
  const trace =
    value.match(/（[A-Z][A-Z0-9_]* · ([^）]+)）/)?.[1] ??
    value.match(/trace[_ ]?id\s*[:：=]\s*([\w-]+)/i)?.[1];
  if (enabled)
    return (
      <>
        {value}
        {trace && <CopyTrace value={trace} />}
      </>
    );
  const message = publicText(value);
  return (
    <>
      {message && message !== "操作未完成" && message !== "请求失败"
        ? message
        : "操作未完成，请核对当前状态或联系管理员。"}
    </>
  );
}
function CopyTrace({ value }: { value: string }) {
  const [copied, setCopied] = useState("");
  const [error, setError] = useState(false);
  return (
    <>
      <IconButton
        label="复制追踪号"
        variant="quiet"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(value);
            setCopied(value);
            setError(false);
          } catch {
            setError(true);
          }
        }}
      >
        {copied === value ? <Check size={14} /> : <Copy size={14} />}
      </IconButton>
      {error && <span role="alert">请手动复制追踪号</span>}
    </>
  );
}
export function TraceId({ value }: { value?: string | null }) {
  return (
    <DebugOnly>
      {value && (
        <span className="debug-trace">
          trace_id <code>{value}</code>
          <CopyTrace value={value} />
        </span>
      )}
    </DebugOnly>
  );
}
