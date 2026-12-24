/** 页面、录制和无障碍文字共用同一条时间线，时间以秒为单位。 */
import {
  ChartNoAxesCombined,
  Workflow,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";

export type SceneId = "report" | "team" | "update";
type FiveSteps<Value> = readonly [Value, Value, Value, Value, Value];
export interface Scene {
  id: SceneId;
  title: string;
  short: string;
  icon: LucideIcon;
  duration: number;
  starts: FiveSteps<number>;
  steps: FiveSteps<string>;
  outcome: string;
  condition: string;
}
export const scenes: readonly Scene[] = [
  {
    id: "report",
    title: "企业报表工作流",
    short: "经营周报",
    icon: ChartNoAxesCombined,
    duration: 15,
    starts: [0, 2.5, 5, 8, 11.5],
    steps: [
      "周一按时读取订单",
      "分析销售异常",
      "生成图表与周报",
      "负责人确认",
      "推送给管理层",
    ],
    outcome: "一周销售涨了 12.8%，周四却跌了两成。",
    condition:
      "示例按周汇总订单，标出周四的销售低点。接好数据源、审批和通知渠道后，负责人核对一次就能安排推送。",
  },
  {
    id: "team",
    title: "多 Agent 协作",
    short: "助手协作",
    icon: Workflow,
    duration: 15,
    starts: [0, 2, 5, 8, 11.5],
    steps: [
      "总控拆解任务",
      "三位助手并行处理",
      "财务交接数据",
      "合规交接结果",
      "汇总交付简报",
    ],
    outcome: "财务和合规同步复核，会前只收一份简报。",
    condition:
      "以月度复盘为例，演示多助手分工、交接和汇总。看板与开放 A2A 跨系统协同为方案示意，落地需对接业务系统。",
  },
  {
    id: "update",
    title: "安全隐私与持续更新",
    short: "隔离与更新",
    icon: ShieldCheck,
    duration: 18,
    starts: [0, 3, 6.5, 10, 13.5],
    steps: [
      "自有服务器部署",
      "隔离接入模型",
      "一键检查更新",
      "签名校验与升级",
      "健康检查与回滚",
    ],
    outcome: "先看清数据发往哪里，再决定是否升级。",
    condition:
      "演示私有部署与获准 CLI 的接入。平台签名升级和异常自动回滚属于规划，目前 CLI 更新需人工确认，生产升级前需备份。",
  },
];
export interface FrameProps {
  scene: Scene;
  time: number;
}
/** 结束前两秒保留完整交付结果。 */
export function completion(scene: Scene): number {
  return scene.duration - 2;
}
export function phase({ time, scene }: FrameProps): number {
  return scene.starts.filter((start) => time >= start).length - 1;
}
export function progress(
  time: number,
  start: number,
  duration: number,
): number {
  return Math.min(1, Math.max(0, (time - start) / duration));
}
export function ease(fraction: number): number {
  return fraction * fraction * (3 - 2 * fraction);
}
