/** 在对话中展示当前中断及其操作范围，提交和核验均由会话控制器负责。 */
import { Check, Hand, RefreshCw, X } from "lucide-react";
import { useId, type Ref } from "react";
import {
  Button,
  Disclosure,
  Feedback,
  Field,
  Input,
  JsonDetails,
} from "../../components/ui";
import type { AgentApprovalControls } from "./AgentRunApproval";
import "./agent-approval-card.css";

type ApprovalAction = AgentApprovalControls["actions"][number];

class ApprovalDisplay {
  static readonly publishTool = "rules_publish";
  static readonly targetFields = [
    ["name", "名称"],
    ["title", "名称"],
    ["change_id", "变更草稿"],
    ["policy_id", "策略"],
    ["list_id", "名单"],
    ["skill_id", "Skill"],
    ["connection_id", "连接"],
  ] as const;
}

/** 优先展示可辨认的对象名称，完整参数在同一操作下按需展开。 */
function ApprovalActionItem({ action }: { action: ApprovalAction }) {
  const target = ApprovalDisplay.targetFields.find(
    ([key]) => typeof action.args[key] === "string" && action.args[key] !== "",
  );
  return (
    <li className="agent-approval-card__item">
      {action.description && <p>{action.description}</p>}
      <div className="agent-approval-card__meta">
        {target && (
          <span className="agent-approval-card__target">
            <span>{target[1]}</span> {String(action.args[target[0]])}
          </span>
        )}
        <code className="agent-approval-card__tool">{action.name}</code>
      </div>
      {action.args_truncated && (
        <p className="agent-approval-card__hint">当前仅展示部分参数。</p>
      )}
      {Object.keys(action.args).length > 0 && (
        <JsonDetails title="查看参数" value={action.args} />
      )}
    </li>
  );
}

/** 同批工具共用一个决定；只读、停写中及核验阶段由真实运行状态驱动。 */
export function AgentApprovalCard({
  approval,
  regionRef,
}: {
  approval: AgentApprovalControls;
  regionRef: Ref<HTMLElement>;
}) {
  const titleId = useId();
  const { actions, canExecute, ready, pending, verificationOnly } = approval;
  const batch = actions.length > 1;
  const publishing = actions.some(
    (action) => action.name === ApprovalDisplay.publishTool,
  );
  const decisionDisabled = !ready || pending || verificationOnly;
  let status = "";
  if (!canExecute) status = "此操作需要执行权限，请由有权限的用户确认。";
  else if (pending)
    status = verificationOnly ? "正在核验运行状态…" : "正在提交决定…";
  else if (verificationOnly) status = "刷新后可查看最新运行状态。";
  else if (!ready) status = "正在核验暂停状态，随后即可确认。";

  return (
    <section
      className="agent-approval-card"
      aria-labelledby={titleId}
      tabIndex={-1}
      ref={regionRef}
    >
      <div className="agent-approval-card__heading">
        <Hand size={18} aria-hidden="true" />
        <h3 id={titleId}>等待人工确认</h3>
      </div>
      {batch && <p>请一并确认或拒绝以下 {actions.length} 项操作。</p>}
      {actions.length > 0 ? (
        <ul className="agent-approval-card__list" aria-label="待执行操作">
          {actions.map((action, index) => (
            <ApprovalActionItem
              key={`${action.name}:${index}`}
              action={action}
            />
          ))}
        </ul>
      ) : (
        <p className="agent-approval-card__hint">
          此运行未提供待执行操作的明细。
        </p>
      )}
      {publishing && <p>发布前，请先在策略页批准对应的规则版本。</p>}
      {canExecute && (publishing || actions.length === 0) && (
        <Disclosure title="指定审核记录">
          <Field
            label="审核记录 ID"
            hint="可选。留空时由系统匹配已批准的规则版本。"
          >
            <Input
              value={approval.reviewId}
              onChange={(event) => approval.setReviewId(event.target.value)}
              disabled={decisionDisabled}
            />
          </Field>
        </Disclosure>
      )}
      <Feedback placement="inline" error={approval.error} />
      {status && (
        <p className="agent-approval-card__hint" role="status">
          {status}
        </p>
      )}
      {canExecute && (
        <div className="agent-approval-card__actions">
          {verificationOnly ? (
            <Button
              variant="secondary"
              size="medium"
              loading={pending}
              icon={<RefreshCw size={15} aria-hidden="true" />}
              onClick={approval.verify}
            >
              刷新状态
            </Button>
          ) : (
            <>
              <Button
                variant="primary"
                size="medium"
                disabled={decisionDisabled}
                icon={<Check size={15} aria-hidden="true" />}
                onClick={() => approval.decide("approve")}
              >
                {batch ? "全部确认" : "确认执行"}
              </Button>
              <Button
                size="medium"
                disabled={decisionDisabled}
                icon={<X size={15} aria-hidden="true" />}
                onClick={() => approval.decide("reject")}
              >
                {batch ? "全部拒绝" : "拒绝执行"}
              </Button>
            </>
          )}
        </div>
      )}
    </section>
  );
}
