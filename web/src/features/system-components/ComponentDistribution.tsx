/** 组件分布图只在同一计量单位的分子、分母齐全时绘制；文字图例保留每一项读数。 */
import type { ComponentMetrics, SystemComponent } from "./api";

type ChartTone = "accent" | "danger" | "success" | "idle" | "available";
interface Segment {
  label: string;
  value: number;
  tone: ChartTone;
}
interface Distribution {
  title: string;
  total: number;
  unit: string;
  segments: Segment[];
  empty: string;
}
const numbers = new Intl.NumberFormat("zh-CN");

function distributionFor(
  key: SystemComponent["key"],
  metrics?: ComponentMetrics | null,
): Distribution | undefined {
  switch (key) {
    case "api": {
      const api = metrics?.api;
      if (!api || api.server_errors > api.completed_requests) return;
      return {
        title: "HTTP 响应分布",
        total: api.completed_requests,
        unit: "次",
        empty: "尚无已完成请求",
        segments: [
          { label: "5xx", value: api.server_errors, tone: "danger" },
          {
            label: "其他响应",
            value: api.completed_requests - api.server_errors,
            tone: "idle",
          },
        ],
      };
    }
    case "worker": {
      const worker = metrics?.worker?.worker;
      if (worker?.pool_slots == null || worker.active_tasks > worker.pool_slots)
        return;
      return {
        title: "执行槽位占用",
        total: worker.pool_slots,
        unit: "个槽位",
        empty: "已报告槽位为零",
        segments: [
          { label: "执行中", value: worker.active_tasks, tone: "accent" },
          {
            label: "空闲",
            value: worker.pool_slots - worker.active_tasks,
            tone: "available",
          },
        ],
      };
    }
    case "database": {
      const pool = metrics?.database;
      if (
        pool?.checked_out == null ||
        pool.idle == null ||
        pool.capacity == null ||
        pool.checked_out + pool.idle > pool.capacity
      )
        return;
      return {
        title: "连接池分配",
        total: pool.capacity,
        unit: "个连接",
        empty: "已报告容量为零",
        segments: [
          { label: "已借出", value: pool.checked_out, tone: "accent" },
          { label: "空闲", value: pool.idle, tone: "idle" },
          {
            label: "可新建",
            value: pool.capacity - pool.checked_out - pool.idle,
            tone: "available",
          },
        ],
      };
    }
    case "agent_persistence": {
      const sdk = metrics?.agent_persistence;
      if (
        sdk?.present_tables == null ||
        sdk.present_tables > sdk.required_tables
      )
        return;
      return {
        title: "所需表覆盖",
        total: sdk.required_tables,
        unit: "张表",
        empty: "未声明所需表",
        segments: [
          { label: "已识别", value: sdk.present_tables, tone: "success" },
          {
            label: "缺少",
            value: sdk.required_tables - sdk.present_tables,
            tone: "danger",
          },
        ],
      };
    }
  }
}

export function ComponentDistribution({
  componentKey,
  metrics,
}: {
  componentKey: SystemComponent["key"];
  metrics?: ComponentMetrics | null;
}) {
  const chart = distributionFor(componentKey, metrics);
  if (!chart) return null;
  if (chart.total === 0)
    return <p className="component-distribution__empty">{chart.empty}</p>;
  const total = `共 ${numbers.format(chart.total)} ${chart.unit}`;
  const summary = chart.segments
    .map(({ label, value }) => label + " " + numbers.format(value))
    .join("，");
  return (
    <figure
      className="component-distribution"
      role="img"
      aria-label={`${chart.title}，${total}，${summary}`}
    >
      <div className="component-distribution__track" aria-hidden="true">
        {chart.segments.map(({ label, value, tone }) => (
          <i
            key={label}
            className={`component-distribution--${tone}`}
            style={{ flexGrow: value }}
          />
        ))}
      </div>
      <figcaption aria-hidden="true">
        {chart.segments.map(({ label, value, tone }) => (
          <span key={label}>
            <i className={`component-distribution--${tone}`} />
            {label} {numbers.format(value)}
          </span>
        ))}
        <span className="component-distribution__total">{total}</span>
      </figcaption>
    </figure>
  );
}
