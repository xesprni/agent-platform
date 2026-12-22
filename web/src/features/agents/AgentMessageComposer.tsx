/** 草稿按会话隔离；采用新修订后保留原文，发送仍由服务端按固定修订校验。 */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Send } from "lucide-react";
import { jsonObject } from "../../api/contracts";
import { Feedback, Field, Button, Textarea } from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import type { SendAgentMessageRequest } from "../../api/requests";
import "./agent-message-composer.css";
/** 输入区始终提供正文及稳定幂等键；结构化对象只在原消息模式提供。 */
export type AgentMessageInput = Required<
  Pick<SendAgentMessageRequest, "content" | "idempotency_key">
> &
  Pick<SendAgentMessageRequest, "structured_input">;
export function AgentMessageComposer({
  structured,
  disabled,
  editingDisabled = disabled,
  retrying = false,
  mode = "message",
  onSend,
  onDirtyChange,
  actions,
  runControls,
}: {
  structured: boolean;
  disabled: boolean;
  /** 目标读取或运行占用可阻止发送，但不必禁止提前编写。未知提交则冻结输入。 */
  editingDisabled?: boolean;
  retrying?: boolean;
  /** 插队仅发送自然语言纠正；原结构化草稿保持原样。 */
  mode?: "message" | "steering";
  onSend: (input: AgentMessageInput) => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  /** 辅助动作位于表单之外，避免其Portal子表单向消息提交冒泡。 */
  actions?: ReactNode;
  /** 停止等运行控制紧邻发送，辅助读取动作仍位于左侧。 */
  runControls?: ReactNode;
}) {
  const formId = useId();
  const [content, setContent] = useState("");
  const [json, setJson] = useState("{}");
  const [inputError, setInputError] = useState("");
  const [contentError, setContentError] = useState("");
  const [key, setKey] = useState(() => crypto.randomUUID());
  const mutation = useMutation();
  const composing = useRef(false);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  const dirty = content !== "" || json !== "{}";
  const steering = mode === "steering";
  const showStructured = structured && !steering;
  const incompatibleJson = !steering && !structured && json !== "{}";
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  return (
    <div
      className={`agent-message-composer${showStructured || incompatibleJson ? " agent-message-composer--structured" : ""}`}
    >
      {steering && (
        <p className="agent-message-composer__notice muted">
          纠正内容会在当前工具结束后、下一次模型推理前加入。
        </p>
      )}
      <form
        id={formId}
        noValidate
        className="agent-message-composer__form"
        onCompositionStart={() => {
          composing.current = true;
        }}
        onCompositionEnd={() => {
          composing.current = false;
        }}
        onKeyDown={(event) => {
          if (
            event.key !== "Enter" ||
            !(event.metaKey || event.ctrlKey) ||
            composing.current ||
            event.nativeEvent.isComposing ||
            event.nativeEvent.keyCode === 229
          )
            return;
          event.preventDefault();
          if (event.repeat || disabled || mutation.pending || incompatibleJson)
            return;
          event.currentTarget.requestSubmit();
        }}
        onSubmit={(event) => {
          event.preventDefault();
          if (disabled || mutation.pending || incompatibleJson) return;
          if (!showStructured && !content.trim()) {
            setContentError("请输入消息内容。");
            return;
          }
          setContentError("");
          let structuredInput: AgentMessageInput["structured_input"];
          try {
            structuredInput = showStructured
              ? jsonObject.parse(JSON.parse(json))
              : undefined;
          } catch {
            setInputError("请输入有效的 JSON 对象。");
            return;
          }
          setInputError("");
          void mutation.run(async () => {
            await onSend({
              content,
              ...(structuredInput ? { structured_input: structuredInput } : {}),
              idempotency_key: key,
            });
            setContent("");
            if (!steering) setJson("{}");
            setKey(crypto.randomUUID());
          });
        }}
      >
        <fieldset disabled={editingDisabled || mutation.pending}>
          <div className="agent-message-composer__message">
            <Textarea
              aria-label={
                steering ? "纠正消息" : structured ? "附加说明（可选）" : "消息"
              }
              placeholder={
                steering
                  ? "输入需要纠正或补充的内容…"
                  : structured
                    ? "补充说明（可选）"
                    : "输入消息…"
              }
              rows={2}
              required={!showStructured}
              aria-invalid={!showStructured && contentError ? true : undefined}
              aria-describedby={
                !showStructured && contentError
                  ? `${formId}-content-error`
                  : undefined
              }
              value={content}
              onChange={(event) => {
                setContent(event.target.value);
                setContentError("");
                setKey(crypto.randomUUID());
              }}
            />
            {!showStructured && contentError && (
              <p
                id={`${formId}-content-error`}
                className="agent-message-composer__error"
                role="alert"
              >
                {contentError}
              </p>
            )}
          </div>
          {(structured || json !== "{}") && (
            <div
              className="agent-message-composer__structured"
              hidden={steering}
            >
              <Field
                label="结构化 JSON 输入"
                hint="按下一轮目标修订的用户输入 Schema 校验；不包含身份、策略或调度窗口。"
                error={inputError}
              >
                <Textarea
                  rows={5}
                  value={json}
                  required
                  onChange={(event) => {
                    setJson(event.target.value);
                    setInputError("");
                    setKey(crypto.randomUUID());
                  }}
                />
              </Field>
            </div>
          )}
          {incompatibleJson && (
            <p className="agent-message-composer__notice" role="status">
              当前会话配置改为文本输入，原 JSON 已保留。请将 JSON
              恢复为空对象后发送文本，或显式采用支持 JSON
              的配置；不会忽略已有字段。
            </p>
          )}
        </fieldset>
      </form>
      <div className="agent-message-composer__controls">
        <div className="agent-message-composer__actions">{actions}</div>
        <div className="agent-message-composer__submit-actions">
          <span className="agent-message-composer__shortcut muted">
            ⌘ / Ctrl + Enter
          </span>
          {runControls}
          <Button
            className="agent-message-composer__send"
            form={formId}
            type="submit"
            variant="primary"
            disabled={disabled || mutation.pending || incompatibleJson}
          >
            <Send size={14} aria-hidden="true" />
            {retrying ? "核验并重试" : steering ? "插队发送" : "发送"}
          </Button>
        </div>
      </div>
      <Feedback error={mutation.error} />
    </div>
  );
}
