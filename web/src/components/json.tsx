import { useDebugMode, publicText } from "./DebugMode";
/** 原始证据折叠展示和显式应用 JSON 编辑；不改变数据内容。 */
import { memo, useMemo, useEffect, useId, useRef, useState } from "react";
import { jsonObject, type JsonObject } from "../api/contracts";
import { Feedback } from "./feedback";
import { ConfirmationDialog } from "./overlay/ConfirmationDialog";
import { Button, IconButton } from "./Button";
import { Textarea } from "./controls";
import { Copy } from "lucide-react";
import { Disclosure } from "./Disclosure";
import { JsonTree } from "./JsonTree";
import { useToast } from "./Toast";

class JsonDisplayLimits {
  /** 只限制高亮节点数量，不限制原文显示或复制；大型证据避免创建海量 span。 */
  static readonly maxHighlightedCharacters = 100_000;
  static readonly maxHighlightedTokens = 2_000;
}

/** JSON token 只生成 React 文本节点，绝不注入原始 HTML。 */
function JsonTokens({ text }: { text: string }) {
  if (text.length > JsonDisplayLimits.maxHighlightedCharacters) return text;
  // 未闭合字符串也一次消费到末尾，避免在每个转义引号处重新扫描余下全文。
  const tokens = text.split(
    /("(?:\\.|[^"\\])*(?:"\s*:|")?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g,
  );
  if ((tokens.length - 1) / 2 > JsonDisplayLimits.maxHighlightedTokens)
    return text;
  return (
    <>
      {tokens.map((token, index) => {
        const kind = token.startsWith('"')
          ? token.trimEnd().endsWith(":")
            ? "key"
            : "string"
          : /^(true|false|null)$/.test(token)
            ? "literal"
            : /^-?\d/.test(token)
              ? "number"
              : "";
        return kind ? (
          <span key={index} className={`json-token--${kind}`}>
            {token}
          </span>
        ) : (
          token
        );
      })}
    </>
  );
}

export interface CodeBlockProps {
  text: string;
  language?: string;
}

/** 有界代码展示与显式复制；复制失败保留可选中文本并显示错误。 */
export function CodeBlock({ text, language }: CodeBlockProps) {
  const toast = useToast();
  const [feedback, setFeedback] = useState("");
  const [copyError, setCopyError] = useState(false);
  return (
    <div className="code-block">
      <div className="code-block__toolbar">
        {language && <span className="code-block__language">{language}</span>}
        <IconButton
          label="复制内容"
          variant="quiet"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(text);
              setCopyError(false);
              setFeedback("");
              toast.notify({ message: "已复制", key: "copy" });
            } catch {
              setCopyError(true);
              setFeedback("复制失败，请选中文本后手动复制。");
            }
          }}
        >
          <Copy size={14} aria-hidden="true" />
        </IconButton>
      </div>
      <pre className="json-view" tabIndex={0}>
        <code>{language === "json" ? <JsonTokens text={text} /> : text}</code>
      </pre>
      {feedback && (
        <span
          role={copyError ? "alert" : "status"}
          className="code-block__feedback"
        >
          {feedback}
        </span>
      )}
    </div>
  );
}
export const JsonView = memo(function JsonView({
  value,
  initialExpandedKeys,
}: {
  value: unknown;
  /** 初次打开时展开指定的顶层字段，便于直接阅读嵌套结构。 */
  initialExpandedKeys?: readonly string[];
}) {
  const toast = useToast();
  const [copyError, setCopyError] = useState(false);
  const { enabled } = useDebugMode();
  const [raw, setRaw] = useState(false);
  const { text, displayValue } = useMemo(() => {
    const serialized = JSON.stringify(
      value,
      enabled
        ? undefined
        : (key: string, field: unknown) => {
            if (
              /(^|_)(trace_?id|request_?id|correlation_?id|stack_?trace|traceback|error_?code|digest|uuid|hash|raw|metadata)$/i.test(
                key,
              )
            )
              return undefined;
            if (
              key === "code" &&
              typeof field === "string" &&
              /^[A-Z_0-9]+$/.test(field)
            )
              return undefined;
            return typeof field === "string" ? publicText(field) : field;
          },
      2,
    );
    // 树和原文复用一次序列化，兼容 Date/toJSON，避免复制与视图切换再次解析。
    const displayValue: unknown =
      serialized === undefined ? undefined : JSON.parse(serialized);
    return { text: serialized ?? "暂无数据", displayValue };
  }, [value, enabled]);
  if (!enabled)
    return (
      <div className="code-block">
        <JsonTree
          value={displayValue}
          text={text}
          initialExpandedKeys={initialExpandedKeys}
        />
      </div>
    );
  return (
    <div className="code-block">
      <div className="code-block__toolbar">
        <span className="code-block__language">JSON</span>
        <Button variant="quiet" onClick={() => setRaw((current) => !current)}>
          {raw ? "结构视图" : "原文视图"}
        </Button>
        <IconButton
          label="复制内容"
          variant="quiet"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(text);
              setCopyError(false);
              toast.notify({ message: "已复制", key: "copy" });
            } catch {
              setCopyError(true);
            }
          }}
        >
          <Copy size={14} aria-hidden="true" />
        </IconButton>
      </div>
      {raw ? (
        <pre className="json-view" tabIndex={0}>
          <code>
            <JsonTokens text={text} />
          </code>
        </pre>
      ) : (
        <JsonTree
          value={displayValue}
          text={text}
          initialExpandedKeys={initialExpandedKeys}
        />
      )}
      {copyError && (
        <span role="alert" className="code-block__feedback">
          复制失败，请选中文本后手动复制。
        </span>
      )}
    </div>
  );
});
export function JsonDetails({
  value,
  title = "查看原始数据",
  business = false,
}: {
  value: unknown;
  title?: string;
  /** 业务输出即使在普通模式也保留结构视图，原始证据仅限调试。 */
  business?: boolean;
}) {
  if (!useDebugMode().enabled && !business) return null;
  return (
    <div className="json-details">
      <Disclosure title={title} keepMounted={false}>
        <JsonView value={value} />
      </Disclosure>
    </div>
  );
}
export interface JsonEditorProps {
  label: string;
  value: JsonObject;
  /** 返回 false 表示业务校验拒绝，原始输入和 dirty 必须保留。 */
  onApply: (value: JsonObject) => void | boolean;
  disabled?: boolean;
  /** 实时应用可解析的 JSON，本地无效输入仍受草稿保护。 */
  applyOnChange?: boolean;
  /** 报告尚未应用的原始文本，含无效 JSON；卸载和成功应用会解除该来源。 */
  onDirtyChange?: (dirty: boolean) => void;
}

interface JsonDraft {
  text: string;
  appliedText: string;
  baseValue: string;
  observedValue: string;
  error: string;
}

/**
 * JSON 默认在显式应用时进入业务草稿。等价 value 不覆盖输入；收到新权威值时，
 * 干净文本自动同步，未应用文本保留并提供显式重置。跨对象重置须由调用方使用 key。
 */
export function JsonEditor({
  label,
  value,
  onApply,
  disabled = false,
  applyOnChange = false,
  onDirtyChange,
}: JsonEditorProps) {
  const toast = useToast();
  const id = useId();
  const serialized = useMemo(() => JSON.stringify(value, null, 2), [value]);
  const [draft, setDraft] = useState<JsonDraft>(() => ({
    text: serialized,
    appliedText: serialized,
    baseValue: serialized,
    observedValue: serialized,
    error: "",
  }));
  const [resetting, setResetting] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const dirty = draft.text !== draft.appliedText;
  const reportDirty = useRef(onDirtyChange);
  reportDirty.current = onDirtyChange;

  function resetToValue() {
    setDraft({
      text: serialized,
      appliedText: serialized,
      baseValue: serialized,
      observedValue: serialized,
      error: "",
    });
  }

  // 在提交渲染前同步真正变化的权威正文，避免 effect 的迟到覆盖窗口。
  if (serialized !== draft.observedValue) {
    if (dirty || (applyOnChange && serialized === draft.baseValue))
      setDraft({ ...draft, observedValue: serialized });
    else resetToValue();
  }

  useEffect(() => {
    reportDirty.current?.(dirty);
  }, [dirty]);
  useEffect(() => {
    if (!dirty || disabled) setResetting(false);
  }, [dirty, disabled]);
  useEffect(
    () => () => {
      reportDirty.current?.(false);
    },
    [],
  );

  function apply(text: string) {
    const reject = (error: string) =>
      setDraft((current) => ({ ...current, text, error }));
    let parsed: JsonObject;
    try {
      parsed = jsonObject.parse(JSON.parse(text));
    } catch {
      reject("请输入有效 JSON 对象。");
      return;
    }
    const nextValue = JSON.stringify(parsed, null, 2);
    try {
      if (
        (!applyOnChange || nextValue !== serialized) &&
        onApply(parsed) === false
      ) {
        reject("配置未被应用，请检查业务校验提示。");
        return;
      }
    } catch (failure) {
      reject(
        failure instanceof Error && failure.message
          ? `配置未被应用：${failure.message}`
          : "配置未被应用，请检查业务校验提示。",
      );
      return;
    }
    setDraft((current) => ({
      ...current,
      text,
      appliedText: text,
      baseValue: nextValue,
      error: "",
    }));
  }
  return (
    <div className="json-editor">
      <div className="json-editor__heading">
        <label htmlFor={id}>{label}</label>
        <Button
          variant="quiet"
          aria-expanded={!collapsed}
          aria-controls={`${id}-editor`}
          onClick={() => setCollapsed((current) => !current)}
        >
          {collapsed ? "展开编辑器" : "收起编辑器"}
        </Button>
        <IconButton
          label={`复制${label}`}
          variant="quiet"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(draft.text);
              if (!applyOnChange || !dirty)
                setDraft((current) => ({ ...current, error: "" }));
              toast.notify({ message: "已复制", key: "copy" });
            } catch {
              setDraft((current) => ({
                ...current,
                error: "复制失败，请选中文本后手动复制。",
              }));
            }
          }}
        >
          <Copy size={14} aria-hidden="true" />
        </IconButton>
      </div>
      <div id={`${id}-editor`} hidden={collapsed}>
        <Textarea
          id={id}
          spellCheck={false}
          rows={10}
          value={draft.text}
          disabled={disabled}
          aria-invalid={draft.error ? true : undefined}
          aria-describedby={draft.error ? `${id}-error` : undefined}
          onChange={(event) => {
            const text = event.target.value;
            if (applyOnChange) apply(text);
            else setDraft((current) => ({ ...current, text }));
          }}
        />
      </div>
      <div id={`${id}-error`}>
        <Feedback error={draft.error} placement="inline" />
      </div>
      {dirty && serialized !== draft.baseValue && (
        <p role="status">
          配置已更新，当前未应用输入仍保留。
          <Button
            type="button"
            disabled={disabled}
            onClick={() => setResetting(true)}
          >
            使用最新配置
          </Button>
        </p>
      )}
      <div className="json-editor__actions">
        {!applyOnChange && (
          <Button
            type="button"
            disabled={disabled}
            onClick={() => {
              setCollapsed(false);
              apply(draft.text);
            }}
          >
            应用本地配置
          </Button>
        )}
        <Button
          disabled={disabled}
          variant="quiet"
          onClick={() => {
            try {
              const formatted = JSON.stringify(
                jsonObject.parse(JSON.parse(draft.text)),
                null,
                2,
              );
              if (applyOnChange) apply(formatted);
              else
                setDraft((current) => ({
                  ...current,
                  text: formatted,
                  error: "",
                }));
            } catch {
              setDraft((current) => ({
                ...current,
                error: "请输入有效 JSON 对象。",
              }));
            }
          }}
        >
          格式化
        </Button>
      </div>
      <ConfirmationDialog
        open={resetting && dirty && !disabled}
        contextKey={serialized}
        title="放弃未应用的 JSON 输入？"
        description="使用最新配置会替换编辑框中的本地输入，不会提交任何业务修改。"
        confirmLabel="放弃输入并使用最新配置"
        cancelLabel="保留本地输入"
        tone="danger"
        onClose={() => setResetting(false)}
        onConfirm={async () => {
          resetToValue();
        }}
      />
    </div>
  );
}
