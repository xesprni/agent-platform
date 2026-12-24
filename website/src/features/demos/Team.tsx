/** 方案演示中三个角色并行工作，财务与合规交接完成后才允许文档交付。 */
import {
  Check,
  FileText,
  ArrowRight,
  ListChecks,
  CircleCheck,
} from "lucide-react";
import type { ReactElement } from "react";
import { Agent, type Role } from "./Agent";
import { completion, ease, progress, phase, type FrameProps } from "./scenes";
interface Task {
  role: Role;
  name: string;
  work: string;
  result: string;
}
const tasks: readonly Task[] = [
  {
    role: "finance",
    name: "财务分析",
    work: "核对 3 家门店收入",
    result: "月收入 118.6 万元",
  },
  {
    role: "policy",
    name: "合规审查",
    work: "复核外发字段",
    result: "已隐去 6 个手机号",
  },
  {
    role: "writer",
    name: "文档汇报",
    work: "整理月度简报",
    result: "图表与摘要已合并",
  },
];
const handoffs = [
  "拆分为 3 项任务",
  "3 位助手已接单",
  "财务数据已交给文档助手",
  "脱敏结果已交给文档助手",
  "总控助手已汇总",
];
function Wires({
  fraction,
  merge = false,
}: {
  fraction: number;
  merge?: boolean;
}): ReactElement {
  return (
    <svg viewBox="0 0 900 60" className="wires" preserveAspectRatio="none">
      {[140, 450, 760].map((x) => {
        const path = merge
          ? `M${x} 0V10 Q${x} 30 ${(x + 450) / 2} 30T450 50V60`
          : `M450 0V10 Q450 30 ${(x + 450) / 2} 30T${x} 50V60`;
        return (
          <g key={x} fill="none" strokeWidth="2">
            <path d={path} stroke="var(--line)" />
            <path
              d={path}
              stroke="#e88048"
              pathLength="1"
              strokeDasharray="1"
              strokeDashoffset={1 - fraction}
            />
          </g>
        );
      })}
    </svg>
  );
}
export function Team(props: FrameProps): ReactElement {
  const { time, scene } = props;
  const ready = time >= completion(scene);
  return (
    <div className="collaboration">
      <div className="dispatcher">
        <Agent role="lead" time={time} />
        <div>
          <small>总控助手 · 月度复盘</small>
          <strong>“整理本月经营情况，隐去客户信息。”</strong>
        </div>
      </div>
      <Wires fraction={ease(progress(time, 0.35, 1.65))} />
      <div className="tasks">
        {tasks.map((task, index) => {
          const start = scene.starts[1];
          const end = scene.starts[index + 2];
          const portion = progress(time, start, end - start);
          const done = portion === 1;
          return (
            <div key={task.role} className={`task ${task.role}`}>
              <Agent role={task.role} time={time} />
              <strong>{task.name} Bot</strong>
              <small>{done ? task.result : task.work}</small>
              <div className="track">
                <i style={{ width: portion * 100 + "%" }} />
              </div>
              <span>
                {done ? (
                  <>
                    <Check />
                    {index === 2 ? "已汇总" : "已交接"}
                  </>
                ) : portion > 0 ? (
                  `执行中 ${Math.floor(portion * 100)}%`
                ) : (
                  "待分配"
                )}
              </span>
            </div>
          );
        })}
      </div>
      <Wires fraction={ease(progress(time, scene.starts[4], 1.5))} merge />
      <div className={`delivery ${ready ? "success" : ""}`}>
        <ListChecks />
        <span>{handoffs[phase(props)]}</span>
        <ArrowRight />
        <FileText />
        <b>月度经营简报.pdf</b>
        <small>
          {ready ? (
            <>
              <CircleCheck />
              已交付
            </>
          ) : (
            "待交付"
          )}
        </small>
      </div>
    </div>
  );
}
