/** 当前页面的队列采样趋势。采样时间来自服务器，缺失读数保留为断点。 */
import { useEffect, useId, useState } from "react";
import { ChartNoAxesCombined } from "lucide-react";
import { DataTable, Disclosure, Tabs } from "../../components/ui";
import type { QueueDepth } from "./api";
import "./queue-trend.css";

type QueueName = QueueDepth["name"];
type Series = "total" | QueueName;
type Sample = {
  instant: number;
  timestamp: string;
  values: Record<Series, number | null>;
};

const seriesLabels = {
  total: "合计",
  rule: "规则",
  agent: "Agent",
  control: "调度",
} satisfies Record<Series, string>;
const seriesChoices: { value: Series; label: string }[] = [
  { value: "total", label: seriesLabels.total },
  { value: "rule", label: seriesLabels.rule },
  { value: "agent", label: seriesLabels.agent },
  { value: "control", label: seriesLabels.control },
];
class TrendWindow {
  static readonly maxSamples = 24;
}
const countFormat = new Intl.NumberFormat("zh-CN");
const clockFormat = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function readSample(timestamp: string, queues: readonly QueueDepth[]): Sample {
  // Date.parse 保留毫秒；服务器有时返回微秒，补上尾数以区分同一毫秒内的两次采样。
  const fraction = /\.(\d+)/.exec(timestamp)?.[1] ?? "";
  const instant =
    Date.parse(timestamp) + Number(`0.${fraction.slice(3) || "0"}`);
  const values: Sample["values"] = {
    total: null,
    rule: null,
    agent: null,
    control: null,
  };
  for (const queue of queues) values[queue.name] = queue.pending;
  const { rule, agent, control } = values;
  if (rule !== null && agent !== null && control !== null)
    values.total = rule + agent + control;
  return { instant, timestamp, values };
}

function appendSample(history: Sample[], sample: Sample): Sample[] {
  if (history.some((previous) => previous.instant === sample.instant))
    return history;
  return [...history, sample]
    .sort((a, b) => a.instant - b.instant)
    .slice(-TrendWindow.maxSamples);
}

function TrendPlot({ samples, series }: { samples: Sample[]; series: Series }) {
  const first = samples[0];
  const last = samples[samples.length - 1];
  const maximum = Math.max(
    1,
    ...samples.map((sample) => sample.values[series] ?? 0),
  );
  const dots: { x: number; y: number; instant: number }[] = [];
  const path: string[] = [];
  let connected = false;
  for (const sample of samples) {
    const count = sample.values[series];
    if (count === null) {
      connected = false;
      continue;
    }
    const x =
      ((sample.instant - first.instant) / (last.instant - first.instant)) * 100;
    const y = (1 - count / maximum) * 100;
    path.push(`${connected ? "L" : "M"} ${x} ${y}`);
    dots.push({ x, y, instant: sample.instant });
    connected = true;
  }
  const sameDay =
    new Date(first.instant).toDateString() ===
    new Date(last.instant).toDateString();
  const axisClock = sameDay ? clockFormat : dateFormat;
  return (
    <div
      className="queue-trend__figure"
      role="img"
      aria-label={`${seriesLabels[series]}待领取任务趋势，${dots.length} 个有效样本。各次读数见采样明细。`}
    >
      <span className="queue-trend__unit">待领取消息（个）</span>
      <div className="queue-trend__y" aria-hidden="true">
        <span>{countFormat.format(maximum)}</span>
        <span>0</span>
      </div>
      <div className="queue-trend__graph" aria-hidden="true">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" focusable="false">
          <path
            d={path.join(" ")}
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        {dots.map((dot) => (
          <i
            key={dot.instant}
            style={{ left: `${dot.x}%`, top: `${dot.y}%` }}
          />
        ))}
      </div>
      <div className="queue-trend__x" aria-hidden="true">
        <time dateTime={first.timestamp}>
          {axisClock.format(first.instant)}
        </time>
        <time dateTime={last.timestamp}>{axisClock.format(last.instant)}</time>
      </div>
    </div>
  );
}

export function QueueTrend({
  checkedAt,
  queues,
}: {
  checkedAt: string;
  queues: readonly QueueDepth[];
}) {
  const heading = useId();
  const [series, setSeries] = useState<Series>("total");
  const [samples, setSamples] = useState(() => [readSample(checkedAt, queues)]);
  useEffect(() => {
    setSamples((current) =>
      appendSample(current, readSample(checkedAt, queues)),
    );
  }, [checkedAt, queues]);
  const valid = samples.filter(
    (sample) => sample.values[series] !== null,
  ).length;
  return (
    <section className="queue-trend" aria-labelledby={heading}>
      <div className="queue-trend__head">
        <h2 id={heading}>
          <ChartNoAxesCombined size={19} aria-hidden="true" />
          队列积压趋势
        </h2>
        <Tabs
          items={seriesChoices}
          label="趋势队列"
          value={series}
          onChange={setSeries}
        />
      </div>
      {valid >= 2 ? (
        <TrendPlot samples={samples} series={series} />
      ) : (
        <p className="queue-trend__hint">
          {samples.length === 1
            ? "已记录首次检查。重新检查或开启自动刷新后，可查看积压变化。"
            : "当前队列的有效读数不足两次，可在采样明细中查看每次结果。"}
        </p>
      )}
      {samples.length > 1 && (
        <Disclosure
          title={`采样明细（${samples.length} 次）`}
          keepMounted={false}
        >
          <DataTable
            label={`${seriesLabels[series]}待领取消息采样明细`}
            density="compact"
          >
            <thead>
              <tr>
                <th scope="col">采样时间（本地）</th>
                <th scope="col">待领取消息（个）</th>
              </tr>
            </thead>
            <tbody>
              {samples
                .slice()
                .reverse()
                .map((sample) => {
                  const value = sample.values[series];
                  return (
                    <tr key={sample.instant}>
                      <td>
                        <time dateTime={sample.timestamp}>
                          {dateFormat.format(sample.instant)}
                        </time>
                      </td>
                      <td>
                        {value === null ? "未知" : countFormat.format(value)}
                      </td>
                    </tr>
                  );
                })}
            </tbody>
          </DataTable>
        </Disclosure>
      )}
    </section>
  );
}
