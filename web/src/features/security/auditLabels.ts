/** 审计动作保留机器码，目录展示与筛选共用中文名称；历史动作不丢失。 */
export class SecurityAuditLabels {
  static readonly actions: Readonly<Record<string, string>> = Object.freeze({
    "security.agent_persistence.initialization_requested":
      "请求初始化 Agent 对话存储",
    "security.agent_persistence.initialization_completed":
      "完成 Agent 对话存储初始化",
    "auth.login": "登录",
    "auth.logout": "退出登录",
    "auth.reauthenticated": "再次验证身份",
    "auth.activation": "激活账号",
    "auth.password_reset": "完成密码重置",
    "auth.refresh": "刷新会话",
    "auth.refresh.replay": "拒绝会话凭证重放",
    "auth.password.changed": "修改密码",
    "auth.mfa.enabled": "启用 MFA",
    "auth.mfa.disabled": "关闭 MFA",
    "auth.mfa.verify": "验证 MFA",
    "auth.mfa.recovery": "使用 MFA 恢复码",
    "auth.mfa.recovered": "完成 MFA 恢复",
    "security.account.created": "开通账号",
    "security.account.updated": "修改账号资料",
    "security.account.enabled": "启用账号",
    "security.account.disabled": "停用账号",
    "security.account.type_changed": "修改账号类型",
    "security.account.password_reset": "重置账号密码",
    "security.account.mfa_recovery_issued": "颁发 MFA 恢复凭证",
    "security.account.roles_changed": "变更账号角色（历史）",
    "security.role.created": "创建角色（历史）",
    "security.role.updated": "修改角色（历史）",
    "security.logs.list_logs": "查看系统日志列表",
    "security.logs.search_logs": "检索系统日志",
    "security.logs.download_log": "申请下载日志",
    "security.updates.update_status": "查询更新进度",
    "security.updates.check_update": "检查系统更新",
    "security.updates.apply_update": "请求系统更新",
    "security.updates.authorized": "批准更新版本",
    "security.updates.accepted": "执行器已受理",
    "security.policy.updated": "修改安全策略",
    "security.application.created": "登记应用",
    "security.application.updated": "修改应用资料",
    "security.application.credential_issued": "颁发应用凭证",
    "security.application.credential_revoked": "禁用应用凭证",
    "security.application.credential_used": "使用应用凭证",
    "security.application.credential_rejected": "拒绝应用凭证",
    "security.application.evaluation_accepted": "接受应用策略执行",
    "security.application.grants_changed": "修改应用授权（历史）",
    "security.application.budgets_changed": "修改应用预算（历史）",
    "security.application.token_issued": "签发应用令牌（历史）",
    "security.application.token_rejected": "拒绝应用令牌（历史）",
  });

  static readonly outcomes: Readonly<Record<string, string>> = Object.freeze({
    success: "成功",
    denied: "拒绝（历史）",
    rejected: "拒绝",
    failure: "失败",
  });

  static action(code: string): string {
    return this.actions[code] ?? "其他操作";
  }

  static outcome(code: string): string {
    return this.outcomes[code] ?? "其他结果";
  }
}
