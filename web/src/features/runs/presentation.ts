/** 运行类型只作阅读投影；未知协议值原样保留，不能借文案推断执行状态。 */
export class RunPresentation {
  static readonly kindLabels: Readonly<Record<string, string>> = {
    RULE: "规则评估",
    AGENT: "Agent 运行",
    SIMULATION: "策略模拟",
    REPLAY: "历史回放",
    SCHEDULE: "计划运行",
  };
  static readonly modeLabels: Readonly<Record<string, string>> = {
    ONLINE: "线上评估",
    BACKGROUND: "后台运行",
    WORKFLOW: "Workflow 调用",
    REPROCESS: "重新处理",
    CHAT: "Agent 对话",
    DEBUG: "草稿调试",
    ANALYSIS: "历史分析",
    AGENT_REPLAY: "Agent 回放",
    AGENT_SIMULATION: "Agent 模拟",
    SIMULATION: "策略模拟",
    SNAPSHOT_REPLAY: "快照回放",
    SCHEDULED: "计划执行",
    DATA_SCAN: "数据扫描",
    DATA_SCAN_EVENT: "扫描触发",
  };

  static kind(value: string | null | undefined): string {
    return value ? (this.kindLabels[value] ?? value) : "未提供";
  }

  static mode(value: string | null | undefined): string {
    return value ? (this.modeLabels[value] ?? value) : "未提供";
  }

  static label(run: { kind?: string | null; mode?: string | null }): string {
    return run.mode ? this.mode(run.mode) : this.kind(run.kind);
  }
}
