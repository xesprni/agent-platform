import { DiagnosticText, DebugOnly } from "../../components/DebugMode";
/** 当前响应进度保持可见；完整步骤和原始证据使用共享折叠组件按需挂载。 */
import { displayTime } from "../../components/date-time/displayTime";
import {
  ArrowDownLeft,
  Check,
  CircleDot,
  CircleHelp,
  Clock3,
  LoaderCircle,
  X,
} from "lucide-react";
import { Disclosure, JsonDetails, Tooltip } from "../../components/ui";
import {
  type CallChainProjection,
  type CallChainState,
  type CallChainStep,
} from "./callChain";
import { AgentCompactionTiming } from "./AgentCompactionTiming";
import "./agent-call-chain.css";

class CallChainLayout {
  static readonly previewSteps = 3;
  static readonly timeFormat = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  static readonly stateLabels: Readonly<Record<CallChainState, string>> = {
    running: "进行中",
    returned: "已返回",
    failed: "失败",
    waiting: "等待中",
    recorded: "已记录",
    finished: "已完成",
    unknown: "未确认",
  };
  static readonly icons = {
    running: LoaderCircle,
    returned: ArrowDownLeft,
    failed: X,
    waiting: Clock3,
    recorded: CircleDot,
    finished: Check,
    unknown: CircleHelp,
  };
}

function StepIcon({ state }: { state: CallChainState }) {
  const Icon = CallChainLayout.icons[state];
  return (
    <Icon
      size={14}
      aria-hidden="true"
      className={`agent-call-chain__icon agent-call-chain__icon--${state}`}
    />
  );
}

function StepTime({ step }: { step: CallChainStep }) {
  const timestamp = step.endedAt ?? step.startedAt;
  return (
    <span className="agent-call-chain__timing">
      {timestamp ? (
        <Tooltip content={displayTime(timestamp)}>
          <time dateTime={timestamp} tabIndex={0}>
            {CallChainLayout.timeFormat.format(new Date(timestamp))}
          </time>
        </Tooltip>
      ) : (
        <span>时间未记录</span>
      )}
      {step.kind === "tool" ||
      step.kind === "model" ||
      step.kind === "context" ? (
        <span>
          {step.durationSeconds === undefined
            ? "耗时未知"
            : `${step.durationSeconds.toFixed(2)} 秒`}
        </span>
      ) : null}
    </span>
  );
}

function ChainSteps({
  steps,
  label,
}: {
  steps: readonly CallChainStep[];
  label: string;
}) {
  return (
    <ol className="agent-call-chain__steps" aria-label={label}>
      {steps.map((step) => (
        <li
          className={`agent-call-chain__step agent-call-chain__step--${step.state}`}
          key={step.id}
        >
          <StepIcon state={step.state} />
          <div className="agent-call-chain__step-content">
            <div className="agent-call-chain__step-heading">
              <span className="agent-call-chain__step-label">{step.label}</span>
              <span className="agent-call-chain__state">
                {CallChainLayout.stateLabels[step.state]}
              </span>
              <StepTime step={step} />
            </div>
            {step.detail && (
              <p className="agent-call-chain__detail">
                <DiagnosticText value={step.detail} />
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** 纯展示组件；不连接 SSE、不执行工具，也不索取模型内部推理。 */
export function AgentCallChain({
  chain,
  paged = false,
}: {
  chain: CallChainProjection;
  paged?: boolean;
}) {
  if (!chain.current || chain.steps.length === 0) return null;
  const calls = chain.steps.filter((step) =>
    ["model", "tool", "retry", "context"].includes(step.kind),
  );
  const recentSteps = (calls.length ? calls : chain.steps).slice(
    -CallChainLayout.previewSteps,
  );
  return (
    <section
      className="agent-call-chain"
      aria-label="响应调用链"
      data-conversation-scroll-anchor=""
    >
      <div
        className="agent-call-chain__current"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <StepIcon state={chain.current.state} />
        <span>{chain.current.label}</span>
        <span className="agent-call-chain__state">
          {CallChainLayout.stateLabels[chain.current.state]}
        </span>
      </div>
      {chain.current.context && (
        <div className="agent-call-chain__compaction-progress">
          {chain.current.context.detail && (
            <span>{chain.current.context.detail}</span>
          )}
          <AgentCompactionTiming current={chain.current} />
        </div>
      )}
      <ChainSteps steps={recentSteps} label="最近调用步骤" />
      <Disclosure
        title={`${paged ? "本页调用步骤" : "完整调用链"}（${chain.steps.length}）`}
        keepMounted={false}
      >
        <ChainSteps steps={chain.steps} label="完整调用步骤" />
        <DebugOnly>
          <Disclosure
            title={`原始事件（${chain.rawEvents.length}）`}
            keepMounted={false}
          >
            {chain.rawEvents.map((event) => (
              <div className="agent-call-chain__event" key={event.id}>
                <JsonDetails
                  title={`事件 ${event.sequence} · ${event.type}`}
                  value={event}
                />
              </div>
            ))}
          </Disclosure>
        </DebugOnly>
      </Disclosure>
    </section>
  );
}
