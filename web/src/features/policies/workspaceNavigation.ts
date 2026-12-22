/** URL 只表达当前工作视图；草稿、消息和凭据始终留在原组件实例。 */
export class PolicyWorkspaceNavigation {
  static readonly defaultView = "orchestration";
  static readonly views = [
    { value: "orchestration", label: "流程编排" },
    { value: "assistant", label: "Agent 协作" },
    { value: "validation", label: "调试与记录" },
  ];

  static view(search: string): string {
    const value = new URLSearchParams(search).get("view");
    return this.views.some((item) => item.value === value)
      ? (value ?? this.defaultView)
      : this.defaultView;
  }

  /** 仅放行同一候选内的视图切换；候选、返回来源等上下文变化仍经过单一 Guard。 */
  static preservesSession(current: string, next: string): boolean {
    const withoutView = (search: string) => {
      const params = new URLSearchParams(search);
      params.delete("view");
      params.sort();
      return params.toString();
    };
    return withoutView(current) === withoutView(next);
  }
}
