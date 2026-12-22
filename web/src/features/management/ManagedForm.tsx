/** 管理写表单集中防重和结果未知反馈；领域字段与CAS由调用方提供。 */
import type { ReactNode } from "react";
import { Button, Feedback } from "../../components/ui";
import { useManagedAction } from "./useManagedAction";
export interface ManagedFormProps {
  children: ReactNode;
  action: () => Promise<void>;
  verify: () => Promise<void>;
  label?: string;
  disabled?: boolean;
  /** 章节互斥或只读的局部原因；仅解释禁用，不替代写入校验。 */
  disabledReason?: string;
  /** workspace仅用于父级已分配有限高度的任务；字段滚动，唯一提交区固定。 */
  layout?: "document" | "workspace";
  /** 放弃仍由领域页确认和权威重读；提交期间不能绕开防重保护。 */
  discard?: { hasChanges: boolean; onRequest: () => void };
  /** 只清空未提交的本地输入；不重挂写入状态或重新生成幂等标识。 */
  clearInput?: { hasInput: boolean; onClear: () => void };
}
export function ManagedForm({
  children,
  action,
  verify,
  label = "保存修改",
  disabled = false,
  layout = "document",
  discard,
  disabledReason,
  clearInput,
}: ManagedFormProps) {
  const state = useManagedAction();
  const hasInput = clearInput?.hasInput;
  const clearLocalInput = () => {
    if (!clearInput || state.pending || state.phase !== "ready") return;
    clearInput.onClear();
  };
  const actions = (
    <>
      <Feedback error={state.error} />
      {state.phase !== "ready" && (
        <p role="status">
          {state.phase === "unknown"
            ? "写入结果尚未确认；请核验，不要重复提交。"
            : "写入已提交。"}
        </p>
      )}
      {disabledReason && <p role="status">{disabledReason}</p>}
      <div className="management-actions">
        <Button
          variant="primary"
          type="submit"
          loading={state.pending}
          disabled={disabled || state.phase !== "ready"}
        >
          {label}
        </Button>
        {discard?.hasChanges && (
          <>
            <Button
              disabled={state.pending || state.phase !== "ready"}
              onClick={() => {
                if (!state.pending && state.phase === "ready")
                  discard.onRequest();
              }}
            >
              放弃本地修改
            </Button>
            <span className="management-form__draft-state" aria-live="polite">
              有未保存的修改
            </span>
          </>
        )}
        {clearInput && (
          <>
            <Button
              disabled={!hasInput || state.pending || state.phase !== "ready"}
              onClick={clearLocalInput}
            >
              清空输入
            </Button>
            {hasInput && !state.pending && state.phase === "ready" && (
              <span className="management-form__draft-state" aria-live="polite">
                尚未提交的凭证输入
              </span>
            )}
          </>
        )}
        {state.phase !== "ready" && (
          <Button
            loading={state.pending}
            onClick={() => void state.verify(verify)}
          >
            核验最新状态
          </Button>
        )}
      </div>
    </>
  );
  return (
    <form
      className={`management-form${layout === "workspace" ? " management-form--workspace" : ""}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (disabled || state.phase !== "ready") return;
        void state.execute(action, verify);
      }}
    >
      <fieldset disabled={disabled || state.pending || state.phase !== "ready"}>
        {children}
      </fieldset>
      {layout === "workspace" ? (
        <div
          className="management-form__footer"
          role="group"
          aria-label="表单操作"
        >
          {actions}
        </div>
      ) : (
        actions
      )}
    </form>
  );
}
