/** 将同一服务端快照中的读数归到组件，保留未采集、零和探测失败的区别。 */
import type { ComponentMetrics, SystemComponent } from "./api";

type Reading = readonly [label: string, value: string | null];
type OptionalNumber = number | null | undefined;
const numberFormat = new Intl.NumberFormat("zh-CN", {
  maximumFractionDigits: 2,
});
const localTimestamp = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const secondsPerMinute = 60;
const secondsPerHour = secondsPerMinute * 60;
const secondsPerDay = secondsPerHour * 24;
const bytesPerUnit = 1024;
const byteUnits = ["B", "KiB", "MiB", "GiB", "TiB"] as const;

function measure(value: OptionalNumber, unit = ""): string | null {
  return value == null ? null : numberFormat.format(value) + unit;
}

function uptime(seconds: OptionalNumber): string | null {
  if (seconds == null) return null;
  if (seconds >= secondsPerDay)
    return `${Math.floor(seconds / secondsPerDay)} 天 ${Math.floor((seconds % secondsPerDay) / secondsPerHour)} 时`;
  if (seconds >= secondsPerHour)
    return `${Math.floor(seconds / secondsPerHour)} 时 ${Math.floor((seconds % secondsPerHour) / secondsPerMinute)} 分`;
  if (seconds >= secondsPerMinute)
    return `${Math.floor(seconds / secondsPerMinute)} 分 ${Math.floor(seconds % secondsPerMinute)} 秒`;
  return measure(seconds, " 秒");
}

function bytes(value: OptionalNumber): string | null {
  if (value == null) return null;
  let unit = 0;
  while (value >= bytesPerUnit && unit < byteUnits.length - 1) {
    value /= bytesPerUnit;
    unit++;
  }
  return measure(value, ` ${byteUnits[unit]}`);
}

function readProbe(result: boolean | null | undefined): string | null {
  if (result == null) return null;
  return result ? "成功" : "失败";
}

function tableCoverage(
  present: OptionalNumber,
  required: OptionalNumber,
): string | null {
  if (present == null && required == null) return null;
  return `${measure(present) ?? "未知"} / ${measure(required) ?? "未知"}`;
}

function readingsFor(
  component: SystemComponent,
  metrics?: ComponentMetrics | null,
): Reading[] {
  switch (component.key) {
    case "api": {
      const api = metrics?.api;
      return [
        ["运行时长", uptime(api?.uptime_seconds)],
        ["已完成请求", measure(api?.completed_requests)],
        ["服务端错误（5xx）", measure(api?.server_errors)],
        ["平均请求耗时", measure(api?.mean_duration_ms, " ms")],
      ];
    }
    case "worker": {
      const role = metrics?.worker;
      return [
        ["执行中任务", measure(role?.worker?.active_tasks)],
        ["并发槽位", measure(role?.worker?.pool_slots)],
        ["距上次心跳", measure(role?.heartbeat_age_seconds, " 秒")],
      ];
    }
    case "beat": {
      const role = metrics?.beat;
      return [
        ["距上次心跳", measure(role?.heartbeat_age_seconds, " 秒")],
        ["调度周期", measure(role?.beat?.tick_interval_seconds, " 秒")],
        ["租约时长", measure(role?.beat?.lease_seconds, " 秒")],
        [
          "最近成功投递",
          role?.beat?.last_published_at
            ? localTimestamp.format(new Date(role.beat.last_published_at))
            : null,
        ],
      ];
    }
    case "kafka_ingress":
    case "result_delivery":
      return [
        [
          "距上次心跳",
          measure(metrics?.[component.key]?.heartbeat_age_seconds, " 秒"),
        ],
      ];
    case "database": {
      const pool = metrics?.database;
      return [
        ["已借出连接", measure(pool?.checked_out)],
        ["池内空闲连接", measure(pool?.idle)],
        ["连接池容量", measure(pool?.capacity)],
        ["查询探测耗时", measure(component.latency_ms, " ms")],
      ];
    }
    case "broker": {
      const broker = metrics?.broker;
      return [
        ["入口节点内存", bytes(broker?.used_memory_bytes)],
        ["入口节点客户端", measure(broker?.connected_clients)],
        ["PING 耗时", measure(component.latency_ms, " ms")],
      ];
    }
    case "agent_persistence": {
      const sdk = metrics?.agent_persistence;
      return [
        [
          "已建表 / 所需表",
          tableCoverage(sdk?.present_tables, sdk?.required_tables),
        ],
        ["Checkpoint 读取", readProbe(sdk?.checkpoint_readable)],
        ["Store 读取", readProbe(sdk?.store_readable)],
      ];
    }
  }
}

export function ComponentReadings({
  component,
  metrics,
}: {
  component: SystemComponent;
  metrics?: ComponentMetrics | null;
}) {
  return (
    <dl className="component-readings">
      {readingsFor(component, metrics).map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd data-unknown={value == null}>{value ?? "未采集"}</dd>
        </div>
      ))}
    </dl>
  );
}
