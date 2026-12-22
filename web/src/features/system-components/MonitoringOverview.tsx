/** 展示同一次检查的队列积压和组件健康分布；缺失的队列读数保留为未知。 */
import { Activity, Layers3 } from "lucide-react";
import type { QueueDepth, SystemComponent } from "./api";

const queueNames = {
  rule: "规则任务",
  agent: "Agent 任务",
  control: "调度任务",
} satisfies Record<QueueDepth["name"], string>;
const queueOrder: readonly QueueDepth["name"][] = ["rule", "agent", "control"];
const numberFormat = new Intl.NumberFormat("zh-CN");

function QueueBacklog({ queues }: { queues: readonly QueueDepth[] }) {
  const byName = new Map(queues.map(({ name, pending }) => [name, pending]));
  const rows = queueOrder.map((name) => ({
    name,
    pending: byName.get(name) ?? null,
  }));
  const total = rows.reduce<number | null>(
    (sum, { pending }) =>
      sum === null || pending === null ? null : sum + pending,
    0,
  );

  return (
    <section
      className="component-monitor__queues"
      aria-labelledby="queue-backlog-heading"
    >
      <h2 className="component-monitor__title" id="queue-backlog-heading">
        <Layers3 aria-hidden="true" size={19} />
        队列积压
      </h2>
      <div className="component-monitor__queue-body">
        <dl className="queue-total">
          <dt>待领取任务</dt>
          <dd className={total === null ? "queue-total__unknown" : undefined}>
            {total === null ? (
              "未知"
            ) : (
              <>
                <span>{numberFormat.format(total)}</span>
                <small>个</small>
              </>
            )}
          </dd>
        </dl>
        <ul className="queue-depths" aria-label="各队列待领取任务数">
          {rows.map(({ name, pending }) => (
            <li key={name}>
              <span className="queue-depths__name">
                {queueNames[name]} <code>{name}</code>
              </span>
              <span
                aria-hidden="true"
                className="queue-depths__track"
                data-known={total !== null}
              >
                {total !== null && total > 0 && pending !== null && (
                  <i style={{ width: `${(pending / total) * 100}%` }} />
                )}
              </span>
              <strong
                className={
                  pending === null ? "queue-depths__unknown" : undefined
                }
              >
                {pending === null ? "未知" : numberFormat.format(pending)}
              </strong>
            </li>
          ))}
        </ul>
      </div>
      <p className="component-monitor__caption">
        {total === null
          ? "队列读数不完整，暂时无法计算待领取总数。"
          : "统计共享队列中等待 Worker 领取的消息。"}
      </p>
    </section>
  );
}

const healthGroups = {
  healthy: { label: "运行正常", color: "var(--success)" },
  failed: { label: "故障", color: "var(--danger)" },
  attention: { label: "待处理", color: "var(--warning)" },
  unknown: { label: "待确认", color: "var(--control-border)" },
};
type HealthGroup = keyof typeof healthGroups;
const healthByState: Record<SystemComponent["state"], HealthGroup> = {
  ready: "healthy",
  standby: "healthy",
  starting: "unknown",
  unobserved: "unknown",
  unavailable: "failed",
  inconsistent: "failed",
  needs_initialization: "attention",
};
const healthOrder: readonly HealthGroup[] = [
  "healthy",
  "failed",
  "attention",
  "unknown",
];

/** 正常包含就绪与备用，启动中和未观测归入待确认，核心进程故障与缺表分开展示。 */
function ComponentHealth({
  components,
}: {
  components: readonly SystemComponent[];
}) {
  const counts: Record<HealthGroup, number> = {
    healthy: 0,
    failed: 0,
    attention: 0,
    unknown: 0,
  };
  for (const component of components) counts[healthByState[component.state]]++;
  let boundary = 0;
  const stops = healthOrder.map((group) => {
    const start = boundary;
    boundary += components.length
      ? (counts[group] / components.length) * 100
      : 0;
    return `${healthGroups[group].color} ${start}% ${boundary}%`;
  });
  return (
    <section
      className="component-monitor__health"
      aria-labelledby="component-health-heading"
    >
      <h2 id="component-health-heading" className="component-monitor__title">
        <Activity aria-hidden="true" size={19} />
        组件健康
      </h2>
      <div className="component-health__body">
        <div
          className="component-health__ring"
          aria-hidden="true"
          style={{
            background: components.length
              ? `conic-gradient(${stops.join(", ")})`
              : "var(--border)",
          }}
        >
          <div>
            <strong>
              {counts.healthy}
              <small> / {components.length}</small>
            </strong>
            <span>正常组件</span>
          </div>
        </div>
        <dl className="component-health__legend">
          {healthOrder.map((group) => (
            <div key={group}>
              <dt>
                <i
                  aria-hidden="true"
                  style={{ background: healthGroups[group].color }}
                />
                {healthGroups[group].label}
              </dt>
              <dd>{counts[group]}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

export function MonitoringOverview({
  queues,
  components,
}: {
  queues: readonly QueueDepth[];
  components: readonly SystemComponent[];
}) {
  return (
    <div className="component-monitor">
      <QueueBacklog queues={queues} />
      <ComponentHealth components={components} />
    </div>
  );
}
