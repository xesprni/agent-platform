/** 自动生成自项目 FastAPI OpenAPI；请运行 pnpm api:generate，禁止手工修改。 */
export interface paths {
  "/admin/platform/accounts": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Accounts
     * @description 读取独立权限保护的账号目录。
     */
    get: operations["accounts_admin_platform_accounts_get"];
    put?: never;
    /**
     * Create Account
     * @description 开通待激活账号，一次秘密响应禁止缓存。
     */
    post: operations["create_account_admin_platform_accounts_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/accounts/{account_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Account
     * @description 读取同租户账号详情。
     */
    get: operations["account_admin_platform_accounts__account_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Update Account
     * @description 以期望修订修改资料与可选账号类型。
     */
    patch: operations["update_account_admin_platform_accounts__account_id__patch"];
    trace?: never;
  };
  "/admin/platform/accounts/{account_id}/disable": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Disable Account
     * @description 停用并使旧认证代数失效。
     */
    post: operations["disable_account_admin_platform_accounts__account_id__disable_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/accounts/{account_id}/enable": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Enable Account
     * @description 启用时不恢复任何旧认证状态。
     */
    post: operations["enable_account_admin_platform_accounts__account_id__enable_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/accounts/{account_id}/recover-mfa": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Recover Mfa
     * @description 仅签发受限凭据；目标需当前密码消费，不向管理员返回目标JWT。
     */
    post: operations["recover_mfa_admin_platform_accounts__account_id__recover_mfa_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/accounts/{account_id}/reset-password": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reset Password
     * @description 管理员仅拿到受限恢复凭证，不能取得目标JWT。
     */
    post: operations["reset_password_admin_platform_accounts__account_id__reset_password_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Connections
     * @description 分页读取当前租户的连接。
     */
    get: operations["connections_admin_platform_agent_cli_connections_get"];
    put?: never;
    /**
     * Connect
     * @description 验证并原子保存连接与私有草稿。
     */
    post: operations["connect_admin_platform_agent_cli_connections_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections/{asset_id}/api-key": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Replace Key
     * @description 验证并替换 API Key，旧认证立即失效。
     */
    post: operations["replace_key_admin_platform_agent_cli_connections__asset_id__api_key_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections/{asset_id}/check": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Check
     * @description 检查批准目标和版本优先级。
     */
    post: operations["check_admin_platform_agent_cli_connections__asset_id__check_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections/{asset_id}/enabled": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Enabled
     * @description 按预期修订启停租户范围的 CLI 连接。
     */
    post: operations["enabled_admin_platform_agent_cli_connections__asset_id__enabled_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections/{asset_id}/upgrade": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Upgrade
     * @description 首条进度前完成授权、目标及并发预检，HTTP 拒绝由统一异常处理器审计。
     */
    post: operations["upgrade_admin_platform_agent_cli_connections__asset_id__upgrade_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/connections/{asset_id}/verify": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Verify
     * @description 验证指定连接，可能产生模型费用。
     */
    post: operations["verify_admin_platform_agent_cli_connections__asset_id__verify_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/logins": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Begin Login
     * @description 发起限时官方设备码登录，不接收回调、口令或令牌。
     */
    post: operations["begin_login_admin_platform_agent_cli_logins_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/logins/{login_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Poll Login
     * @description 仅原管理台会话可读取挑战和验证状态。
     */
    get: operations["poll_login_admin_platform_agent_cli_logins__login_id__get"];
    put?: never;
    post?: never;
    /**
     * Cancel Login
     * @description 取消等待并销毁隔离环境。
     */
    delete: operations["cancel_login_admin_platform_agent_cli_logins__login_id__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/logins/{login_id}/finish": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Finish Login
     * @description 一次性消费验证结果，创建草稿或替换目标连接的当前凭据。
     */
    post: operations["finish_login_admin_platform_agent_cli_logins__login_id__finish_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-cli/presets": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Presets
     * @description 在 API 隔离运行环境检测预设，Worker 调用前独立复核。
     */
    get: operations["presets_admin_platform_agent_cli_presets_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-resources/database": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Database Resources
     * @description 列出账号执行可选连接；不要求旧 Doris Grant，也不向外部源发送探测。
     */
    get: operations["database_resources_admin_platform_agent_resources_database_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-resources/doris": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Doris Resources
     * @description 只读取已登记授权，不连接 Doris，不输出地址或密钥。
     */
    get: operations["doris_resources_admin_platform_agent_resources_doris_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Run Detail */
    get: operations["run_detail_admin_platform_agent_runs__run_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/cancel": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Cancel */
    post: operations["cancel_admin_platform_agent_runs__run_id__cancel_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/events": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Events
     * @description 事件序号绑定当前 run，实时复验账号；流式等待期间不占用数据库连接。
     */
    get: operations["events_admin_platform_agent_runs__run_id__events_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/events/page": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Event Page
     * @description 读取本人历史运行的调用证据或公开回复分片，游标按运行内序号前进。
     */
    get: operations["event_page_admin_platform_agent_runs__run_id__events_page_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/resume": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Resume */
    post: operations["resume_admin_platform_agent_runs__run_id__resume_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/steering": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Steering Messages
     * @description 恢复有界纠正状态，读历史不会重新发送指令。
     */
    get: operations["steering_messages_admin_platform_agent_runs__run_id__steering_get"];
    put?: never;
    /**
     * Steer
     * @description 受理普通用户纠正，当前工具结束后在下一模型边界加入上下文。
     */
    post: operations["steer_admin_platform_agent_runs__run_id__steering_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-runs/{run_id}/usage": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Run Usage
     * @description 全账本摘要加有界明细页，未知供应商usage不视为0。
     */
    get: operations["run_usage_admin_platform_agent_runs__run_id__usage_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-threads": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Threads */
    get: operations["threads_admin_platform_agent_threads_get"];
    put?: never;
    /** Create Thread */
    post: operations["create_thread_admin_platform_agent_threads_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-threads/{thread_id}/messages": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Messages */
    get: operations["messages_admin_platform_agent_threads__thread_id__messages_get"];
    put?: never;
    /** Send */
    post: operations["send_admin_platform_agent_threads__thread_id__messages_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-threads/{thread_id}/messages/page": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Message Page
     * @description 读取最新消息页或按当前会话消息UUID翻页；不影响已接受运行与原offset接口。
     */
    get: operations["message_page_admin_platform_agent_threads__thread_id__messages_page_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-threads/{thread_id}/profile-revision": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Adopt Profile Revision
     * @description 显式切换已发布配置，不能影响仍在等待/执行的运行。
     */
    post: operations["adopt_profile_revision_admin_platform_agent_threads__thread_id__profile_revision_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-threads/{thread_id}/purge": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Purge Status
     * @description 轮询持久进度；失败由后台继续重试，业务审计始终保留。
     */
    get: operations["purge_status_admin_platform_agent_threads__thread_id__purge_get"];
    put?: never;
    /**
     * Request Purge
     * @description 需要明确确认和原因；返回接受状态不代表 SDK 清理已经完成。
     */
    post: operations["request_purge_admin_platform_agent_threads__thread_id__purge_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agent-tools": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Builtin Tools
     * @description 平台已实现工具目录及当前权限提示；不执行工具。
     */
    get: operations["builtin_tools_admin_platform_agent_tools_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Profiles
     * @description 可选策略协作目录；精确恢复选择仍复用生效授权过滤及计数。
     */
    get: operations["profiles_admin_platform_agents_get"];
    put?: never;
    /** Create */
    post: operations["create_admin_platform_agents_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Detail */
    get: operations["detail_admin_platform_agents__profile_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete
     * @description 软删除Profile；不会提前释放运行writer或删除聊天历史。
     */
    delete: operations["delete_admin_platform_agents__profile_id__delete"];
    options?: never;
    head?: never;
    /** Update */
    patch: operations["update_admin_platform_agents__profile_id__patch"];
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/copies": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Copy Profile
     * @description 复制明确固定修订；新资源默认私有、停用、未发布。
     */
    post: operations["copy_profile_admin_platform_agents__profile_id__copies_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/diff": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Config Diff
     * @description 有界结构比较，不伪造未保存在版本中的元数据历史。
     */
    get: operations["config_diff_admin_platform_agents__profile_id__diff_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/enabled": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Set Enabled
     * @description 启停与编辑共用CAS，生效版本指针不改变。
     */
    post: operations["set_enabled_admin_platform_agents__profile_id__enabled_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/prompt-preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Preview */
    post: operations["preview_admin_platform_agents__profile_id__prompt_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/publish": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Publish */
    post: operations["publish_admin_platform_agents__profile_id__publish_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/rollback": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Rollback */
    post: operations["rollback_admin_platform_agents__profile_id__rollback_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/runs": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Profile Runs
     * @description 本人运行元数据和真实用量摘要；不返回聊天正文。
     */
    get: operations["profile_runs_admin_platform_agents__profile_id__runs_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/runtime-preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Runtime Preview
     * @description 仅预览 v4 的目录、命名空间和中断解释，不执行外部请求。
     */
    post: operations["runtime_preview_admin_platform_agents__profile_id__runtime_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Versions */
    get: operations["versions_admin_platform_agents__profile_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/agents/{profile_id}/versions/{revision}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Version */
    get: operations["version_admin_platform_agents__profile_id__versions__revision__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/applications": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Applications
     * @description 有界应用目录。
     */
    get: operations["applications_admin_platform_applications_get"];
    put?: never;
    /**
     * Create Application
     * @description 原子建立独占service主体及简化应用。
     */
    post: operations["create_application_admin_platform_applications_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/applications/{application_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Application
     * @description 读取同租户应用安全摘要。
     */
    get: operations["application_admin_platform_applications__application_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Update Application
     * @description 资料或启停使用CAS；启停需要原因。
     */
    patch: operations["update_application_admin_platform_applications__application_id__patch"];
    trace?: never;
  };
  "/admin/platform/applications/{application_id}/credentials": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Credential History
     * @description 同租户完整凭据历史，分页响应永不包含秘密。
     */
    get: operations["credential_history_admin_platform_applications__application_id__credentials_get"];
    put?: never;
    /**
     * Credentials
     * @description 一次秘密响应禁止缓存。
     */
    post: operations["credentials_admin_platform_applications__application_id__credentials_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/applications/{application_id}/credentials/{credential_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    /**
     * Revoke
     * @description 禁用凭据立即拒绝新开放请求，不取消已接受运行。
     */
    delete: operations["revoke_admin_platform_applications__application_id__credentials__credential_id__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/audits": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Audits
     * @description 返回授权审计；名单成员原文需要 DATA_READ，历史事实不改写。
     */
    get: operations["audits_admin_platform_audits_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/activate": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Activate
     * @description 一次激活只设置密码，不获取业务登录会话。
     */
    post: operations["activate_admin_platform_auth_activate_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/api-keys/{key_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    /**
     * Revoke Key
     * @description 撤销内部服务key，应用专用主体不能通过此入口生成管理Bearer。
     */
    delete: operations["revoke_key_admin_platform_auth_api_keys__key_id__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/csrf": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Csrf
     * @description 登录前建立绑定引导，刷新后按新Cookie重新获取。
     */
    get: operations["csrf_admin_platform_auth_csrf_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/identities": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Create Identity
     * @description 旧身份管理入口保留既有显式权限边界。
     */
    post: operations["create_identity_admin_platform_auth_identities_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/identities/{identity_id}/api-keys": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Issue Key
     * @description 兼容内部服务key明文仅一次返回。
     */
    post: operations["issue_key_admin_platform_auth_identities__identity_id__api_keys_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/login": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Login
     * @description 所有人工账号默认须完成 MFA 才能访问业务。只有显式本机开发模式允许密码登录。
     */
    post: operations["login_admin_platform_auth_login_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/logout": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Logout
     * @description 浏览器以当前refresh Cookie及来源/CSRF撤销该会话；无Cookie时要求有效Bearer。
     */
    post: operations["logout_admin_platform_auth_logout_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/logout-all": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Logout All
     * @description 退出全部设备，同时提升凭据epoch。
     */
    post: operations["logout_all_admin_platform_auth_logout_all_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/me": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Me
     * @description 保持原扁平身份响应，同时返回当前因子与会话截止摘要。
     */
    get: operations["me_admin_platform_auth_me_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/me/theme": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Read Theme
     * @description 读取登录账号的完整主题，未设置时返回系统默认快照。
     */
    get: operations["read_theme_admin_platform_auth_me_theme_get"];
    /**
     * Save Theme
     * @description 按本人主题修订保存，成功后所有设备重新读取时生效。
     */
    put: operations["save_theme_admin_platform_auth_me_theme_put"];
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/mfa/confirm": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Confirm
     * @description 本人确认后启用MFA；替换全新会话并一次返回恢复码。
     */
    post: operations["confirm_admin_platform_auth_mfa_confirm_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/mfa/disable": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Disable
     * @description 验证本人当前密码及已绑定动态码或恢复码，成功后撤销旧会话并关闭验证器。
     */
    post: operations["disable_admin_platform_auth_mfa_disable_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/mfa/enroll": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Enroll
     * @description 创建短期待确认绑定，秘密只显示一次。
     */
    post: operations["enroll_admin_platform_auth_mfa_enroll_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/mfa/recover": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Recover Mfa
     * @description 本人以当前密码和专用凭据恢复MFA；完成后正常重登，不签发会话。
     */
    post: operations["recover_mfa_admin_platform_auth_mfa_recover_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/mfa/verify": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Verify Mfa
     * @description MFA挑战不可直接作为Bearer；OTP/恢复码在事务内单次消费。
     */
    post: operations["verify_mfa_admin_platform_auth_mfa_verify_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/password": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    /**
     * Password
     * @description 管理员使用当前密码和已绑定因子改密，成功后所有设备重新登录。
     */
    put: operations["password_admin_platform_auth_password_put"];
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/reauthenticate": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reauthenticate
     * @description 按当前会话的认证方式验证本人，成功后记录实际认证时间。
     */
    post: operations["reauthenticate_admin_platform_auth_reauthenticate_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/refresh": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Refresh
     * @description 只通过安全Cookie续期，不接受正文或URL的refresh。
     */
    post: operations["refresh_admin_platform_auth_refresh_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/reset-password": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reset Password
     * @description 消费受限恢复凭据，不更改MFA启用事实。
     */
    post: operations["reset_password_admin_platform_auth_reset_password_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/session/activity": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Activity
     * @description 按最小间隔记录本人活动，绝不提高认证等级或延长会话。
     */
    post: operations["activity_admin_platform_auth_session_activity_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/sessions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Sessions
     * @description 分页读取本人设备会话。
     */
    get: operations["sessions_admin_platform_auth_sessions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/sessions/{session_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    /**
     * Revoke Session
     * @description 只能撤销本人会话，无法通过公开UUID越权。
     */
    delete: operations["revoke_session_admin_platform_auth_sessions__session_id__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/auth/setup": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Setup Status
     * @description 首次打开管理台时读取部署租户的当前安装状态。
     */
    get: operations["setup_status_admin_platform_auth_setup_get"];
    put?: never;
    /**
     * Setup Console
     * @description 验证来源与 CSRF，在首次设置窗口内准备 Agent 状态表并创建管理员。
     */
    post: operations["setup_console_admin_platform_auth_setup_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Team
     * @description 工作台目录。
     */
    get: operations["team_admin_platform_bots_get"];
    put?: never;
    /**
     * Create
     * @description 创建角色和唯一主页。
     */
    post: operations["create_admin_platform_bots_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Workspace
     * @description 读取任务、会话和记忆。
     */
    get: operations["workspace_admin_platform_bots__uid__get"];
    /**
     * Update
     * @description 更新设置和发布修订。
     */
    put: operations["update_admin_platform_bots__uid__put"];
    post?: never;
    /**
     * Archive
     * @description 归档角色。
     */
    delete: operations["archive_admin_platform_bots__uid__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/agent.json": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Preview
     * @description 预览卡片不代表已经对外开放。
     */
    get: operations["preview_admin_platform_bots__uid__agent_json_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/chats": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Chat
     * @description 新建任务对话。
     */
    post: operations["chat_admin_platform_bots__uid__chats_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/chats/{chat_uid}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * History
     * @description 查看运行和协作。
     */
    get: operations["history_admin_platform_bots__uid__chats__chat_uid__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/chats/{chat_uid}/delegate": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Delegate
     * @description 发起受控交接或提问。
     */
    post: operations["delegate_admin_platform_bots__uid__chats__chat_uid__delegate_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/chats/{chat_uid}/send": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Send
     * @description 提交个人消息。
     */
    post: operations["send_admin_platform_bots__uid__chats__chat_uid__send_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/items/{item}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Change
     * @description 记录进展或回答确认问题。
     */
    post: operations["change_admin_platform_bots__uid__items__item__post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/memories": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Add Memory
     * @description 新增记忆。
     */
    post: operations["add_memory_admin_platform_bots__uid__memories_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/memories/{record}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    /**
     * Edit Memory
     * @description 修改记忆。
     */
    put: operations["edit_memory_admin_platform_bots__uid__memories__record__put"];
    post?: never;
    /**
     * Forget
     * @description 遗忘单条记忆。
     */
    delete: operations["forget_admin_platform_bots__uid__memories__record__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/remotes": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Register
     * @description 登记远端卡片。
     */
    post: operations["register_admin_platform_bots__uid__remotes_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/bots/{uid}/remotes/{remote}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    /**
     * Disable
     * @description 关闭远端。
     */
    delete: operations["disable_admin_platform_bots__uid__remotes__remote__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Changes
     * @description 分页候选，可按策略过滤。
     */
    get: operations["changes_admin_platform_changes_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Change
     * @description 读取候选与检查报告。
     */
    get: operations["change_admin_platform_changes__change_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Save Change
     * @description 保存会作废原检查和审批。
     */
    patch: operations["save_change_admin_platform_changes__change_id__patch"];
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/approve": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Approve
     * @description 仅真实人工身份可创建批准。
     */
    post: operations["approve_admin_platform_changes__change_id__approve_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/check": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Check
     * @description 真实图和规则编译，不伪造历史回放状态。
     */
    post: operations["check_admin_platform_changes__change_id__check_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/diff": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Diff
     * @description 文本差异由权威版本生成。
     */
    get: operations["diff_admin_platform_changes__change_id__diff_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/history": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Review History
     * @description 查询人工审核记录及精确内容绑定，不根据当前状态伪造历史批准。
     */
    get: operations["review_history_admin_platform_changes__change_id__history_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/kafka-input-preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Preview
     * @description 预览未保存映射，响应永远是NOT_RUN。
     */
    post: operations["preview_admin_platform_changes__change_id__kafka_input_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/kafka-input-sources": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Sources
     * @description 分页返回候选策略的触发器元数据。
     */
    get: operations["sources_admin_platform_changes__change_id__kafka_input_sources_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/kafka-input-sources/{trigger_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Source
     * @description 精确读取所选来源修订，不隐式升级Schema。
     */
    get: operations["source_admin_platform_changes__change_id__kafka_input_sources__trigger_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/publish": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Publish
     * @description 带幂等键发布，版本冲突不自动 rebase。
     */
    post: operations["publish_admin_platform_changes__change_id__publish_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/reject": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reject
     * @description 仅人工拒绝；保留审核事实并将新 revision 退回待编辑草稿。
     */
    post: operations["reject_admin_platform_changes__change_id__reject_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/rollout": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Start Rollout
     * @description 开始灰度；独立路由防止旧服务把灰度命令当作普通全量发布。
     */
    post: operations["start_rollout_admin_platform_changes__change_id__rollout_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/simulate": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Simulate
     * @description 同 Runner 执行候选，实际输入输出留存为 SIMULATION 运行。
     */
    post: operations["simulate_admin_platform_changes__change_id__simulate_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/changes/{change_id}/submit-review": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Submit Review
     * @description 提交精确候选给人工审核。
     */
    post: operations["submit_review_admin_platform_changes__change_id__submit_review_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * List Connections
     * @description 有界分页；明文凭据与密文均不返回。
     */
    get: operations["list_connections_admin_platform_connections_get"];
    put?: never;
    /**
     * Create
     * @description 创建配置和独立秘密。
     */
    post: operations["create_admin_platform_connections_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Get
     * @description 读取公开登记信息。
     */
    get: operations["get_admin_platform_connections__connection_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete
     * @description 软删除拒绝未来新租约，本进程已有租约按有界期限排空。
     */
    delete: operations["delete_admin_platform_connections__connection_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update State
     * @description 停用先落库再通知本进程池排空，其他进程 resolver 同样实时拒绝。
     */
    patch: operations["update_state_admin_platform_connections__connection_id__patch"];
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}/doris-grants": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    /** Grant Doris */
    put: operations["grant_doris_admin_platform_connections__connection_id__doris_grants_put"];
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}/metrics": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Metrics
     * @description 当前 API 进程中此租户/连接的指标，不能代表整个 Worker 集群。
     */
    get: operations["metrics_admin_platform_connections__connection_id__metrics_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}/revisions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * History
     * @description 公开固定修订和凭据兼容状态，软删除后仍保留审计读取。
     */
    get: operations["history_admin_platform_connections__connection_id__revisions_get"];
    put?: never;
    /**
     * Revise
     * @description 新版本必须显式 CAS，不覆盖旧运行配置。
     */
    post: operations["revise_admin_platform_connections__connection_id__revisions_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}/rotate-credential": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Rotate
     * @description 先真实测试新凭据，再 CAS 代次切换；旧池在后续租约中排空。
     */
    post: operations["rotate_admin_platform_connections__connection_id__rotate_credential_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/{connection_id}/test": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Test
     * @description 返回真实连接测试结论，不把登记成功当成连接成功。
     */
    post: operations["test_admin_platform_connections__connection_id__test_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/connections/test": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Test Draft
     * @description 只探测当前草稿；释放认证读取事务后外部I/O，不登记连接或保存凭据。
     */
    post: operations["test_draft_admin_platform_connections_test_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/database-executions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * List Receipts
     * @description 按私人 run_id 发现回执身份，只返回有界摘要，不加载完整结果行。
     */
    get: operations["list_receipts_admin_platform_database_executions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/database-executions/{execution_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Get Receipt
     * @description 读取回执，无回源或重发副作用；PENDING 明确返回 unknown 完成状态。
     */
    get: operations["get_receipt_admin_platform_database_executions__execution_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/deliveries": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Deliveries
     * @description 列表只返回小摘要，按策略、运行、类型和状态在服务端筛选。
     */
    get: operations["deliveries_admin_platform_deliveries_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/deliveries/{identifier}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Delivery
     * @description 固定命令可能含显式选择的源字段，遵循证据data.read权限。
     */
    get: operations["delivery_admin_platform_deliveries__identifier__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/deliveries/{identifier}/attempts": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Attempts
     * @description 读取逐次确认状态，不重新访问目标。
     */
    get: operations["attempts_admin_platform_deliveries__identifier__attempts_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/deliveries/{identifier}/retry": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Retry
     * @description 只排队指定目标补投，不重新执行策略，也不改变旧载荷。
     */
    post: operations["retry_admin_platform_deliveries__identifier__retry_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/deliveries/channels": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Channels
     * @description 集中查看按 Workflow 版本发布的外部投递目标。
     */
    get: operations["channels_admin_platform_deliveries_channels_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/delivery-destinations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Destinations */
    get: operations["destinations_admin_platform_delivery_destinations_get"];
    put?: never;
    /** Create */
    post: operations["create_admin_platform_delivery_destinations_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/delivery-destinations/{identifier}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Get */
    get: operations["get_admin_platform_delivery_destinations__identifier__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /** Update */
    patch: operations["update_admin_platform_delivery_destinations__identifier__patch"];
    trace?: never;
  };
  "/admin/platform/delivery-destinations/{identifier}/delete": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Delete */
    post: operations["delete_admin_platform_delivery_destinations__identifier__delete_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/delivery-destinations/{identifier}/enabled": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Enabled */
    post: operations["enabled_admin_platform_delivery_destinations__identifier__enabled_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/delivery-destinations/{identifier}/history": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** History */
    get: operations["history_admin_platform_delivery_destinations__identifier__history_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/delivery-destinations/{identifier}/restore": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Restore */
    post: operations["restore_admin_platform_delivery_destinations__identifier__restore_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/diagnostics/logs": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * List Logs
     * @description 列出授权目录的当前及历史角色日志。
     */
    get: operations["list_logs_admin_platform_diagnostics_logs_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/diagnostics/logs/download": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Download Log
     * @description 打开后才构造文件名响应头，不重开用户可替换的路径。
     */
    get: operations["download_log_admin_platform_diagnostics_logs_download_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/diagnostics/logs/search": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Search Logs
     * @description 按字节游标从新向旧检索。
     */
    get: operations["search_logs_admin_platform_diagnostics_logs_search_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/evaluations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Evaluations
     * @description 按业务场景和编号查询正式评估历史；仅返回公开结果，不读取敏感证据。
     */
    get: operations["evaluations_admin_platform_evaluations_get"];
    put?: never;
    /**
     * Evaluate
     * @description 事务接受并固定版本，由 control 派发；不等待外部数据或模型。
     */
    post: operations["evaluate_admin_platform_evaluations_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/evaluations/{run_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Run
     * @description 只返回公开运行结果。
     */
    get: operations["run_admin_platform_evaluations__run_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/evaluations/{run_id}/trace": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Trace
     * @description trace 可能包含特征值，要求独立数据读取能力。
     */
    get: operations["trace_admin_platform_evaluations__run_id__trace_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/evaluations/latest": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Latest Evaluation
     * @description 返回最新提交的真实状态；静态路由必须先于按运行 ID 的动态路由。
     */
    get: operations["latest_evaluation_admin_platform_evaluations_latest_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/history/agent-runs/{run_id}/reports": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * List Run Reports
     * @description 固定最多10条本人运行产物摘要，未加载部分明确标记截断。
     */
    get: operations["list_run_reports_admin_platform_history_agent_runs__run_id__reports_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/history/reports/{report_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Get Report
     * @description 返回本人且当前仍可见的不可变报告。
     */
    get: operations["get_report_admin_platform_history_reports__report_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/direct-topics": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Create Direct Topic */
    post: operations["create_direct_topic_admin_platform_kafka_direct_topics_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/direct-topics/operations/{operation_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Direct Topic Operation */
    get: operations["direct_topic_operation_admin_platform_kafka_direct_topics_operations__operation_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/direct-topics/routes/{route_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /** Update Direct Topic */
    patch: operations["update_direct_topic_admin_platform_kafka_direct_topics_routes__route_id__patch"];
    trace?: never;
  };
  "/admin/platform/kafka/messages": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Messages
     * @description 按策略/状态/来源/时间分页，不携带原文。
     */
    get: operations["messages_admin_platform_kafka_messages_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Message
     * @description 读取可见消息摘要，不能借此获取原文。
     */
    get: operations["message_admin_platform_kafka_messages__message_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/attempts": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Attempts
     * @description 读取接收提交尝试，不与 Worker 运行尝试混淆。
     */
    get: operations["attempts_admin_platform_kafka_messages__message_id__attempts_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/operations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Operations
     * @description 查看操作与关联运行，不发起恢复。
     */
    get: operations["operations_admin_platform_kafka_messages__message_id__operations_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/payload": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Payload
     * @description 独立 data.read 权限保护二进制原文及 headers。
     */
    get: operations["payload_admin_platform_kafka_messages__message_id__payload_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/replay": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Replay
     * @description 持久接受快照回放，由现有调度执行；不在 HTTP 事务中执行策略。
     */
    post: operations["replay_admin_platform_kafka_messages__message_id__replay_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/reprocess": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reprocess
     * @description 新建正式运行；同次确认幂等，来源证据不覆盖。
     */
    post: operations["reprocess_admin_platform_kafka_messages__message_id__reprocess_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/retry": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Retry
     * @description 重试原先暂时失败的提交，已接受消息只关联首个运行。
     */
    post: operations["retry_admin_platform_kafka_messages__message_id__retry_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/routes": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Message Routes
     * @description 分页查看同一原文命中的各策略处理事实。
     */
    get: operations["message_routes_admin_platform_kafka_messages__message_id__routes_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/routes/{route_id}/attempts": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Route Attempts
     * @description 读取精确策略分支的接受尝试。
     */
    get: operations["route_attempts_admin_platform_kafka_messages__message_id__routes__route_id__attempts_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/routes/{route_id}/replay": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Replay Route
     * @description 仅回放选中策略的关联快照，不重新采集或外发。
     */
    post: operations["replay_route_admin_platform_kafka_messages__message_id__routes__route_id__replay_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/routes/{route_id}/reprocess": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Reprocess Route
     * @description 按选中策略的原运行创建新正式运行。
     */
    post: operations["reprocess_route_admin_platform_kafka_messages__message_id__routes__route_id__reprocess_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/{message_id}/routes/{route_id}/retry": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Retry Route
     * @description 只重试选中策略的首次接受，其他分支不重复执行。
     */
    post: operations["retry_route_admin_platform_kafka_messages__message_id__routes__route_id__retry_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/messages/statistics": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Statistics
     * @description 查看当前筛选下的持久积压和保存体积，不加载原文。
     */
    get: operations["statistics_admin_platform_kafka_messages_statistics_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/routing-preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Preview Routes
     * @description 只预览样例命中，不连接 Broker 或执行 Workflow。
     */
    post: operations["preview_routes_admin_platform_kafka_routing_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/subscriptions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Subscriptions
     * @description 选择 Topic 时读取共享订阅及既有消费起点。
     */
    get: operations["subscriptions_admin_platform_kafka_subscriptions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/subscriptions/{subscription_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Update Subscription
     * @description 所有触发器停用后可切换共享公开修订，位置不重置。
     */
    patch: operations["update_subscription_admin_platform_kafka_subscriptions__subscription_id__patch"];
    trace?: never;
  };
  "/admin/platform/kafka/subscriptions/{subscription_id}/connection": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Direct Topic Source */
    get: operations["direct_topic_source_admin_platform_kafka_subscriptions__subscription_id__connection_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/topic-routes": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Create Topic Routes
     * @description 一次提交同一 Topic 的全部新增路由；任何失败均回滚。
     */
    post: operations["create_topic_routes_admin_platform_kafka_topic_routes_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/triggers": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Triggers
     * @description 按来源/Topic/策略查询触发器，不返回秘密。
     */
    get: operations["triggers_admin_platform_kafka_triggers_get"];
    put?: never;
    /**
     * Create Trigger
     * @description 显式创建 Topic 与策略绑定，首次订阅必须选择消费起点。
     */
    post: operations["create_trigger_admin_platform_kafka_triggers_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/triggers/{trigger_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Trigger
     * @description 读取触发器公开配置及关联名称。
     */
    get: operations["trigger_admin_platform_kafka_triggers__trigger_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Update Trigger
     * @description CAS 修改配置，只影响新消息匹配。
     */
    patch: operations["update_trigger_admin_platform_kafka_triggers__trigger_id__patch"];
    trace?: never;
  };
  "/admin/platform/kafka/triggers/{trigger_id}/enabled": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Trigger Enabled
     * @description 按修订启停；已接收分支不被取消。
     */
    post: operations["trigger_enabled_admin_platform_kafka_triggers__trigger_id__enabled_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/kafka/triggers/{trigger_id}/revisions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Trigger Revisions
     * @description 有界读取不可变公开修订。
     */
    get: operations["trigger_revisions_admin_platform_kafka_triggers__trigger_id__revisions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Bases
     * @description 按名称查看本租户知识库。
     */
    get: operations["bases_admin_platform_knowledge_bases_get"];
    put?: never;
    /**
     * Create
     * @description 新建知识库并写入初始修订。
     */
    post: operations["create_admin_platform_knowledge_bases_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/{base_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Detail
     * @description 读取当前目录详情。
     */
    get: operations["detail_admin_platform_knowledge_bases__base_id__get"];
    put?: never;
    post?: never;
    /**
     * Remove
     * @description 软删除知识库并撤销新检索。
     */
    delete: operations["remove_admin_platform_knowledge_bases__base_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update
     * @description 原子保存名称、说明和可用状态。
     */
    patch: operations["update_admin_platform_knowledge_bases__base_id__patch"];
    trace?: never;
  };
  "/admin/platform/knowledge-bases/{base_id}/articles": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Articles
     * @description 可查看当前条目或指定修订中的条目。
     */
    get: operations["articles_admin_platform_knowledge_bases__base_id__articles_get"];
    put?: never;
    /**
     * Create Article
     * @description 创建有来源的问答条目。
     */
    post: operations["create_article_admin_platform_knowledge_bases__base_id__articles_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/{base_id}/articles/{article_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Article
     * @description 通过条目 ID 和知识库修订查阅引用的原文。
     */
    get: operations["article_admin_platform_knowledge_bases__base_id__articles__article_id__get"];
    put?: never;
    post?: never;
    /**
     * Remove Article
     * @description 从当前知识库撤下条目，历史修订保留。
     */
    delete: operations["remove_article_admin_platform_knowledge_bases__base_id__articles__article_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update Article
     * @description 按条目修订防止覆盖并发编辑。
     */
    patch: operations["update_article_admin_platform_knowledge_bases__base_id__articles__article_id__patch"];
    trace?: never;
  };
  "/admin/platform/knowledge-bases/{base_id}/search": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Search
     * @description 使用与流程节点相同的检索逻辑试查。
     */
    post: operations["search_admin_platform_knowledge_bases__base_id__search_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/{base_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Versions
     * @description 列出供流程固定引用的修订元数据。
     */
    get: operations["versions_admin_platform_knowledge_bases__base_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * List Spaces
     * @description 当前租户知识空间分页。
     */
    get: operations["list_spaces_admin_platform_knowledge_bases_spaces_get"];
    put?: never;
    /**
     * Create Space
     * @description 新建独立空间根目录。
     */
    post: operations["create_space_admin_platform_knowledge_bases_spaces_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Space
     * @description 查看空间元信息。
     */
    get: operations["space_admin_platform_knowledge_bases_spaces__base_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete Space
     * @description 整库撤权并删除。
     */
    delete: operations["delete_space_admin_platform_knowledge_bases_spaces__base_id__delete"];
    options?: never;
    head?: never;
    /**
     * Edit Space
     * @description 更新空间启停及名称。
     */
    patch: operations["edit_space_admin_platform_knowledge_bases_spaces__base_id__patch"];
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}/browse": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Browse
     * @description 浏览当前目录或子树。
     */
    post: operations["browse_admin_platform_knowledge_bases_spaces__base_id__browse_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}/cleanup": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Retry Cleanup
     * @description 幂等清理已撤权知识库，未撤权的库不能调用。
     */
    post: operations["retry_cleanup_admin_platform_knowledge_bases_spaces__base_id__cleanup_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}/content": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Content
     * @description 读取摘要、概览或全文。
     */
    post: operations["content_admin_platform_knowledge_bases_spaces__base_id__content_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}/documents": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Upload
     * @description 上传 Markdown 或纯文本。
     */
    post: operations["upload_admin_platform_knowledge_bases_spaces__base_id__documents_post"];
    /**
     * Remove Resource
     * @description 递归删除指定文档或目录。
     */
    delete: operations["remove_resource_admin_platform_knowledge_bases_spaces__base_id__documents_delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/{base_id}/search": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Find
     * @description 语义或路径查找。
     */
    post: operations["find_admin_platform_knowledge_bases_spaces__base_id__search_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/knowledge-bases/spaces/health": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Health
     * @description 检查当前租户认证和服务就绪状态。
     */
    get: operations["health_admin_platform_knowledge_bases_spaces_health_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcps
     * @description 部署默认项单独展示，不作为可编辑资产参与分页或绑定。
     */
    get: operations["mcps_admin_platform_mcp_connections_get"];
    put?: never;
    /** Create Mcp */
    post: operations["create_mcp_admin_platform_mcp_connections_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcp Detail
     * @description 返回非秘密配置供详情页检查。
     */
    get: operations["mcp_detail_admin_platform_mcp_connections__asset_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete Asset
     * @description 软删除目录资源并撤销后续调用，保留修订与固定历史。
     */
    delete: operations["delete_asset_admin_platform_mcp_connections__asset_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update Mcp
     * @description 更新 MCP 白名单、端点、启停或可选密钥。
     */
    patch: operations["update_mcp_admin_platform_mcp_connections__asset_id__patch"];
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}/catalog": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcp Catalog
     * @description 列出固定修订登记白名单；Schema 仍须运行时发现核验。
     */
    get: operations["mcp_catalog_admin_platform_mcp_connections__asset_id__catalog_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}/test": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Test Mcp */
    post: operations["test_mcp_admin_platform_mcp_connections__asset_id__test_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}/version-options": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcp Connections Version Options
     * @description 分页版本元数据；正文使用明确修订的详情端点。
     */
    get: operations["mcp_connections_version_options_admin_platform_mcp_connections__asset_id__version_options_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcp Versions
     * @description 展示远端连接历史版本，恢复仍按 run 冻结目录执行。
     */
    get: operations["mcp_versions_admin_platform_mcp_connections__asset_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/{asset_id}/versions/{revision}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Mcp Connections Version Detail
     * @description 读取固定历史正文，不回退 latest。
     */
    get: operations["mcp_connections_version_detail_admin_platform_mcp_connections__asset_id__versions__revision__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/default": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Default Mcp Detail
     * @description 仅展示非秘密配置及本地授权清单，不触发握手。
     */
    get: operations["default_mcp_detail_admin_platform_mcp_connections_default_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/mcp-connections/default/test": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Test Default Mcp
     * @description 只发现可用工具。复用进程连接池，网络等待期间释放鉴权事务。
     */
    post: operations["test_default_mcp_admin_platform_mcp_connections_default_test_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Models
     * @description 只有 Agent 模型选择器显式请求 CLI，旧目录和 Workflow 保留 HTTP 协议。
     */
    get: operations["models_admin_platform_model_connections_get"];
    put?: never;
    /** Create Model */
    post: operations["create_model_admin_platform_model_connections_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model
     * @description 完整详情限 HTTP 模型。metadata_only 同时可解析 CLI 标签，绝不加载绑定或凭据。
     */
    get: operations["model_admin_platform_model_connections__asset_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete Asset
     * @description 软删除目录资源并撤销后续调用，保留修订与固定历史。
     */
    delete: operations["delete_asset_admin_platform_model_connections__asset_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update Model
     * @description CAS 保存模型配置、启停或密钥轮换，不返回任何凭据。
     */
    patch: operations["update_model_admin_platform_model_connections__asset_id__patch"];
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}/catalog": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model Catalog
     * @description 投影已登记的模型能力；不解密凭据、不调用供应商发现接口。
     */
    get: operations["model_catalog_admin_platform_model_connections__asset_id__catalog_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}/test": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Test Model
     * @description 指定模型时执行一次短对话；旧调用可继续探测模型目录。
     */
    post: operations["test_model_admin_platform_model_connections__asset_id__test_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}/version-options": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model Connections Version Options
     * @description 分页版本元数据；正文使用明确修订的详情端点。
     */
    get: operations["model_connections_version_options_admin_platform_model_connections__asset_id__version_options_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model Versions
     * @description 展示不可变历史配置，不包含历史秘密。
     */
    get: operations["model_versions_admin_platform_model_connections__asset_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-connections/{asset_id}/versions/{revision}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model Connections Version Detail
     * @description 读取固定历史正文，不回退 latest。
     */
    get: operations["model_connections_version_detail_admin_platform_model_connections__asset_id__versions__revision__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-providers": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Model Providers
     * @description 列出已核对的接入模板和实际登记数量。
     */
    get: operations["model_providers_admin_platform_model_providers_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/model-providers/openrouter/models": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Openrouter Models */
    get: operations["openrouter_models_admin_platform_model_providers_openrouter_models_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Policies
     * @description 分页只扫描本租户策略。
     */
    get: operations["policies_admin_platform_policies_get"];
    put?: never;
    /**
     * Create Policy
     * @description 创建独立场景。
     */
    post: operations["create_policy_admin_platform_policies_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Policy
     * @description 读取策略详情。
     */
    get: operations["policy_admin_platform_policies__policy_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete Policy
     * @description 确认删除目录入口，历史版本及运行仍保留。
     */
    delete: operations["delete_policy_admin_platform_policies__policy_id__delete"];
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/business-domain": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Set Workflow Domain
     * @description 为 Workflow 分配或调整业务域，已有执行场景与版本继续有效。
     */
    patch: operations["set_workflow_domain_admin_platform_policies__policy_id__business_domain_patch"];
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/changes": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Create Change
     * @description 从当前基线创建草稿。
     */
    post: operations["create_change_admin_platform_policies__policy_id__changes_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/entrypoints": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Workflow Entrypoints
     * @description 流程画布读取当前绑定入口，管理操作仍走原触发器接口。
     */
    get: operations["workflow_entrypoints_admin_platform_policies__policy_id__entrypoints_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/operations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Workflow Operations
     * @description 读取此流程与候选的操作日志，不暴露配置正文或审计原始载荷。
     */
    get: operations["workflow_operations_admin_platform_policies__policy_id__operations_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/restore": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Restore Policy
     * @description 恢复软删策略入口，历史版本和运行事实保持不变。
     */
    post: operations["restore_policy_admin_platform_policies__policy_id__restore_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/rollback": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Rollback
     * @description 回到已审核历史版本，必须 CAS 当前版本。
     */
    post: operations["rollback_admin_platform_policies__policy_id__rollback_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/rollout": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Policy Rollout
     * @description 读取本租户最近一轮灰度及其受理统计，尚无记录时返回 null。
     */
    get: operations["policy_rollout_admin_platform_policies__policy_id__rollout_get"];
    put?: never;
    /**
     * Update Rollout
     * @description 按当前灰度修订调整、停止或晋级，只影响后续新受理。
     */
    post: operations["update_rollout_admin_platform_policies__policy_id__rollout_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/state": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Set Workflow State
     * @description 暂停或恢复当前已发布版本；与新运行接受共用父流程行锁。
     */
    patch: operations["set_workflow_state_admin_platform_policies__policy_id__state_patch"];
    trace?: never;
  };
  "/admin/platform/policies/{policy_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Versions
     * @description 列出不可变历史版本。
     */
    get: operations["versions_admin_platform_policies__policy_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/policy-llm/tools": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Tools
     * @description 返回无需审批工具的可用性；强制审批项展示明确原因且不可执行。
     */
    get: operations["tools_admin_platform_policy_llm_tools_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/replays": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Replay
     * @description 执行原版本或指定候选，返回行为与覆盖报告。
     */
    post: operations["replay_admin_platform_replays_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/replays/{run_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Report
     * @description 按持久运行事实重新生成同一报告。
     */
    get: operations["report_admin_platform_replays__run_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/rulesets/preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Preview Ruleset Node
     * @description 预览未保存的纯规则节点，不建立 Workflow 运行。
     */
    post: operations["preview_ruleset_node_admin_platform_rulesets_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Runs
     * @description 可见运行按类型、状态与策略交集分页；列表和总数使用同一身份及筛选条件。
     */
    get: operations["runs_admin_platform_runs_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Run
     * @description 只返回公开运行结果。
     */
    get: operations["run_admin_platform_runs__run_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/attempts": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Attempts
     * @description 有界读取实际领取环境与失败证据，复用 trace 的数据权限和私有运行约束。
     */
    get: operations["attempts_admin_platform_runs__run_id__attempts_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/cancel": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Cancel
     * @description 取消立即使旧执行令牌失效。
     */
    post: operations["cancel_admin_platform_runs__run_id__cancel_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/graph": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Graph
     * @description 只读取已接受运行的固定 graph，不追随当前策略或草稿，不返回整个 bundle。
     */
    get: operations["graph_admin_platform_runs__run_id__graph_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/messages": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Run Messages
     * @description 从已授权运行反查全部关联消息。
     */
    get: operations["run_messages_admin_platform_runs__run_id__messages_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/snapshots": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Snapshots
     * @description 消费快照与输入仅授权人员可见；分页不跨租户。
     */
    get: operations["snapshots_admin_platform_runs__run_id__snapshots_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/runs/{run_id}/trace": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Trace
     * @description trace 可能包含特征值，要求独立数据读取能力。
     */
    get: operations["trace_admin_platform_runs__run_id__trace_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** List Schedules */
    get: operations["list_schedules_admin_platform_schedules_get"];
    put?: never;
    /** Create */
    post: operations["create_admin_platform_schedules_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Get */
    get: operations["get_admin_platform_schedules__schedule_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /** Update */
    patch: operations["update_admin_platform_schedules__schedule_id__patch"];
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/pause": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Pause */
    post: operations["pause_admin_platform_schedules__schedule_id__pause_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/resume": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Resume */
    post: operations["resume_admin_platform_schedules__schedule_id__resume_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/trigger": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Trigger */
    post: operations["trigger_admin_platform_schedules__schedule_id__trigger_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/triggers": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** History */
    get: operations["history_admin_platform_schedules__schedule_id__triggers_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/triggers/{trigger_id}/report": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Report
     * @description 计划管理身份读取指定分析报告；服务层执行关联授权并记录读取审计。
     */
    get: operations["report_admin_platform_schedules__schedule_id__triggers__trigger_id__report_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/{schedule_id}/triggers/{trigger_id}/reports/{report_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Artifact
     * @description 只读取真实触发关联的确定性产物，不暴露私人会话。
     */
    get: operations["artifact_admin_platform_schedules__schedule_id__triggers__trigger_id__reports__report_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/schedules/preview": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Preview
     * @description 展示同一 cron 算法的未来时刻与 DST 语义。
     */
    post: operations["preview_admin_platform_schedules_preview_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/security/events": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Events
     * @description 保留匿名事件的脱敏投影；普通read没有此读取能力。
     */
    get: operations["events_admin_platform_security_events_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/security/policy": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Policy
     * @description 读取安全策略，不因读取隐式创建策略行。
     */
    get: operations["policy_admin_platform_security_policy_get"];
    /**
     * Update Policy
     * @description 近期人工验证后更新策略并写入原因。
     */
    put: operations["update_policy_admin_platform_security_policy_put"];
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/skills": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Skills */
    get: operations["skills_admin_platform_skills_get"];
    put?: never;
    /** Create Skill */
    post: operations["create_skill_admin_platform_skills_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/skills/{asset_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Skill
     * @description 默认返回正文；轻量模式用于离页绑定名称和启停状态解析。
     */
    get: operations["skill_admin_platform_skills__asset_id__get"];
    put?: never;
    post?: never;
    /**
     * Delete Asset
     * @description 软删除目录资源并撤销后续调用，保留修订与固定历史。
     */
    delete: operations["delete_asset_admin_platform_skills__asset_id__delete"];
    options?: never;
    head?: never;
    /**
     * Update Skill Asset
     * @description 统一修改 Skill 内容/元数据/启停；原 revisions 接口继续可用。
     */
    patch: operations["update_skill_asset_admin_platform_skills__asset_id__patch"];
    trace?: never;
  };
  "/admin/platform/skills/{asset_id}/revisions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /** Revise Skill */
    post: operations["revise_skill_admin_platform_skills__asset_id__revisions_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/skills/{asset_id}/version-options": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Skills Version Options
     * @description 分页版本元数据；正文使用明确修订的详情端点。
     */
    get: operations["skills_version_options_admin_platform_skills__asset_id__version_options_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/skills/{asset_id}/versions": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /** Skill Versions */
    get: operations["skill_versions_admin_platform_skills__asset_id__versions_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/skills/{asset_id}/versions/{revision}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Skills Version Detail
     * @description 读取固定历史正文，不回退 latest。
     */
    get: operations["skills_version_detail_admin_platform_skills__asset_id__versions__revision__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/system/components": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Components
     * @description 先释放认证连接。旧管理台严格校验组件枚举，显式请求时才返回两个新角色。
     */
    get: operations["components_admin_platform_system_components_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/system/components/agent-persistence/initialize": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Initialize Agent Persistence
     * @description 仅初始化当前部署的 Agent 状态表，在同库多个副本之间互斥。
     */
    post: operations["initialize_agent_persistence_admin_platform_system_components_agent_persistence_initialize_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/system/updates/apply": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Apply Update
     * @description 清单复验后再次锁定会话、提交批准审计，再发送一次指令。回执丢失只能核验。
     */
    post: operations["apply_update_admin_platform_system_updates_apply_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/system/updates/check": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Check Update
     * @description 用户显式请求才检查更新。
     */
    post: operations["check_update_admin_platform_system_updates_check_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/system/updates/status": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Update Status
     * @description 只查询本机进度，不访问发布站。
     */
    get: operations["update_status_admin_platform_system_updates_status_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/workflow-triggers": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Directory
     * @description 每个类别只显示本租户的实例。
     */
    get: operations["directory_admin_platform_workflow_triggers_get"];
    put?: never;
    /**
     * Create
     * @description 单一Workflow和接入应用在创建时固定。
     */
    post: operations["create_admin_platform_workflow_triggers_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/admin/platform/workflow-triggers/{uid}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Detail
     * @description 查看实例资料和入站地址，不返回任何应用秘密。
     */
    get: operations["detail_admin_platform_workflow_triggers__uid__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    /**
     * Update
     * @description 修改说明或暂停/恢复；修订冲突返回409。
     */
    patch: operations["update_admin_platform_workflow_triggers__uid__patch"];
    trace?: never;
  };
  "/admin/platform/workflow-triggers/{uid}/runs": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * History
     * @description 触发历史中的运行仍沿用原运行详情与逐节点追踪入口。
     */
    get: operations["history_admin_platform_workflow_triggers__uid__runs_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/health/live": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Live
     * @description 进程退出或循环长时间停顿时返回 503；外部依赖短暂不可达不触发同步重启。
     */
    get: operations["live_health_live_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/health/ready": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Ready
     * @description 验证角色、数据库和 Redis；schema 与认证密钥使用启动阶段的真实校验结果。
     *
     *     数据库只借用一个 ORM 会话。迁移版本检查和认证密钥解析在应用启动时完成，
     *     此处不再嵌套第二个连接或在每次探针请求重复反射。
     */
    get: operations["ready_health_ready_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/a2a/bots/{bot_uid}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Rpc
     * @description 单请求 JSON-RPC 2.0，鉴权、限流错误保持 HTTP 语义。
     */
    post: operations["rpc_rpc_api_platform_a2a_bots__bot_uid__post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/a2a/bots/{bot_uid}/agent.json": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Discover
     * @description 受限发现。
     */
    get: operations["discover_rpc_api_platform_a2a_bots__bot_uid__agent_json_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/a2a/bots/{bot_uid}/tasks": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Send
     * @description 提交任务。
     */
    post: operations["send_rpc_api_platform_a2a_bots__bot_uid__tasks_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Get
     * @description 查询本应用任务。
     */
    get: operations["get_rpc_api_platform_a2a_bots__bot_uid__tasks__task_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}/cancel": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Cancel
     * @description 取消底层运行。
     */
    post: operations["cancel_rpc_api_platform_a2a_bots__bot_uid__tasks__task_id__cancel_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/evaluations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Evaluations
     * @description 摘要分页与计数均在服务器按本应用和当前授权过滤。
     */
    get: operations["evaluations_rpc_api_platform_evaluations_get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/evaluations/{run_id}": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    /**
     * Evaluation
     * @description 仅安全结果投影，不开放输入、trace、bundle或原始证据。
     */
    get: operations["evaluation_rpc_api_platform_evaluations__run_id__get"];
    put?: never;
    post?: never;
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/policies/{policy_id}/evaluations": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Evaluate
     * @description 202只证明持久受理；幂等命中仍不在POST返回结果。
     */
    post: operations["evaluate_rpc_api_platform_policies__policy_id__evaluations_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
  "/rpc-api/platform/workflow-triggers/{uid}/invoke": {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    get?: never;
    put?: never;
    /**
     * Invoke
     * @description 202仅表示Run已持久接受；最终结果沿既有evaluation地址读取。
     */
    post: operations["invoke_rpc_api_platform_workflow_triggers__uid__invoke_post"];
    delete?: never;
    options?: never;
    head?: never;
    patch?: never;
    trace?: never;
  };
}
export type webhooks = Record<string, never>;
export interface components {
  schemas: {
    /**
     * AccountAction
     * @description 启停及恢复操作必须包含当前修订与原因。
     */
    AccountAction: {
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * AccountCreated
     * @description 明文激活凭证仅本次返回；调用方受控交付。
     */
    AccountCreated: {
      account: components["schemas"]["AccountView"];
      /** Activation Token */
      activation_token: string;
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
    };
    /**
     * AccountMfaRecovery
     * @description 管理员只收到限定恢复凭据，目标仍须验证本人当前密码。
     */
    AccountMfaRecovery: {
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
      /** Recovery Token */
      recovery_token: string;
    };
    /**
     * AccountPage
     * @description 有界账号分页。
     */
    AccountPage: {
      /** Items */
      items: components["schemas"]["AccountView"][];
      /** Total */
      total: number;
    };
    /**
     * AccountReset
     * @description 明文恢复凭证仅本次返回。
     */
    AccountReset: {
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
      /** Reset Token */
      reset_token: string;
    };
    /**
     * AccountView
     * @description 不包含内部键、凭据或认证秘密的账号投影。
     */
    AccountView: {
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Credential State */
      credential_state: string;
      /** Display Name */
      display_name: string;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /**
       * Is Admin
       * @default false
       */
      is_admin?: boolean;
      /** Kind */
      kind: string;
      /** Last Login At */
      last_login_at: string | null;
      /** Mfa Enabled */
      mfa_enabled: boolean;
      /** Permissions */
      permissions: string[];
      /** Revision */
      revision: number;
      /** Roles */
      roles: components["schemas"]["RoleSummary"][];
      /** Username */
      username: string;
    };
    /**
     * Actor
     * @description 从有效账号实时加载的身份；JWT 仅携带稳定标识。
     */
    Actor: {
      /** Id */
      id: string;
      /**
       * Is Admin
       * @default false
       */
      is_admin?: boolean;
      /**
       * Kind
       * @default human
       */
      kind?: string;
      /** Permissions */
      permissions: string[];
      /**
       * Roles
       * @default []
       */
      roles?: components["schemas"]["ActorRoleSummary"][];
      /** Tenant Id */
      tenant_id: string;
      /** Username */
      username: string;
    };
    /**
     * ActorRoleSummary
     * @description 可信身份公开只读的角色来源；无内部键及管理输入。
     */
    ActorRoleSummary: {
      /** Code */
      code: string;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /** Name */
      name: string;
    };
    /**
     * AdoptProfileRevisionCommand
     * @description 显式采用曾发布的配置；空期望值仅用于还未绑定版本的旧会话。
     */
    AdoptProfileRevisionCommand: {
      /** Expected Profile Revision */
      expected_profile_revision: number | null;
      /** Reason */
      reason: string;
      /** Revision */
      revision: number;
    };
    /**
     * RevisionCommand
     * @description 发布针对操作者看到的草稿版本。
     */
    agent_platform__modules__agents__schemas__RevisionCommand: {
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * RevisionCommand
     * @description CAS 冲突时调用方必须重新读取，不静默覆盖。
     */
    agent_platform__modules__changes__schemas__RevisionCommand: {
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * AgentApprovalAction
     * @description 当前中断的一项工具调用，参数只提供已脱敏的有界预览。
     */
    AgentApprovalAction: {
      /** Args */
      args: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Args Truncated
       * @default false
       */
      args_truncated?: boolean;
      /** Description */
      description?: string | null;
      /** Name */
      name: string;
    };
    /**
     * AgentBasicOptions
     * @description 版本化业务分类与新会话默认策略；不承载身份或额外授权。
     */
    AgentBasicOptions: {
      /** Default Policy Id */
      default_policy_id?: string | null;
      /**
       * Scenario
       * @default general
       */
      scenario?: string;
    };
    /**
     * AgentChoice
     * @description 选择具体已发布版本。
     */
    AgentChoice: {
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /** Uid */
      uid: string;
    };
    /**
     * AgentConfig
     * @description 唯一可执行配置；版本历史读取使用原始JSON，不通过本类型补字段升级。
     */
    AgentConfig: {
      basic?: components["schemas"]["AgentBasicOptions"];
      execution?: components["schemas"]["GovernedExecutionOptions"];
      memory?: components["schemas"]["MemoryOptions"];
      model?: components["schemas"]["RequestModelSelection"];
      permissions?: components["schemas"]["ResourcePermissions"];
      prompt?: components["schemas"]["StructuredPromptOptions"];
      /**
       * Schema Version
       * @default 4
       * @constant
       */
      schema_version?: 4;
      /** Skills */
      skills?: components["schemas"]["SkillBinding"][];
      tools?: components["schemas"]["ScopedToolOptions"];
      workspace?: components["schemas"]["WorkspaceOptions"];
    };
    /**
     * AgentEventHistoryKind
     * @description 按已持久化的事件类型区分调用证据与公开回复文本。
     * @enum {string}
     */
    AgentEventHistoryKind: "trace" | "reply";
    /**
     * AgentEventPage
     * @description status 为读取时运行状态，next_after 只在还有匹配事件时提供。
     */
    AgentEventPage: {
      /** Has More */
      has_more: boolean;
      /** Items */
      items: components["schemas"]["AgentHistoryEvent"][];
      /** Next After */
      next_after: number | null;
      /** Run Id */
      run_id: string;
      /** Status */
      status: string;
    };
    /**
     * AgentHistoryEvent
     * @description 与持久 SSE 帧共享公开复合 ID、运行内序号和原始载荷。
     */
    AgentHistoryEvent: {
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Payload */
      payload: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Sequence */
      sequence: number;
      /** Type */
      type: string;
    };
    /**
     * AgentMessagePage
     * @description 有界升序消息页；total是会话消息总量，不是本页之前的消息量。
     */
    AgentMessagePage: {
      /**
       * Before Cursor
       * @description 无游标/before且有更老消息时返回本页最早消息UUID；after模式或已到最早消息时为null
       */
      before_cursor: string | null;
      /**
       * Has More
       * @description 无游标/before时表示还有更老消息；after时表示还有更新消息
       */
      has_more: boolean;
      /** Items */
      items: components["schemas"]["AgentMessageView"][];
      /**
       * Reply Previews
       * @description 本页及 after 锚点中缺少最终回复的终态运行，由运行公开 ID 索引
       */
      reply_previews?: {
        [key: string]: components["schemas"]["AgentReplyPreview"];
      };
      /** Total */
      total: number;
    };
    /**
     * AgentMessageView
     * @description 持久消息的公开投影；run_id用于展示去重，不代表当前运行已完成。
     */
    AgentMessageView: {
      /** Content */
      content: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Role */
      role: string;
      /** Run Id */
      run_id: string;
    };
    /**
     * AgentPolicyContext
     * @description 所选策略/候选的可信绑定；请求输入必须由服务验证后才能固定到运行。
     *
     *     change_id 与 expected_revision 必须同时提供；会话可更新所见修订，不能换候选。
     *     旧会话 policy_id 可继续使用，但没有候选时工具必须显式指定目标。
     */
    AgentPolicyContext: {
      /** Change Id */
      change_id?: string | null;
      /** Expected Revision */
      expected_revision?: number | null;
      /** Policy Id */
      policy_id: string;
    };
    /**
     * AgentReplyPreview
     * @description 终态运行已记录的过程正文；缺少最终回复时，仅展示其公开增量。
     */
    AgentReplyPreview: {
      /** Content */
      content: string;
      /** Truncated */
      truncated: boolean;
    };
    /**
     * AgentRunDetail
     * @description 会话所有者可见的运行状态，等待时额外提供当前批次的确认卡片。
     */
    AgentRunDetail: {
      /** Error */
      error: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Id */
      id: string;
      pending_approval?: components["schemas"]["PendingAgentApproval"] | null;
      /** Profile Revision */
      profile_revision: number;
      /** Request Trace Id */
      request_trace_id?: string | null;
      /** Result */
      result: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Run Id */
      run_id: string;
      /** Status */
      status: string;
      /** Thread Id */
      thread_id: string;
      /** Writer Stopped */
      writer_stopped: boolean;
    };
    /**
     * AgentRunHistoryItem
     * @description 元数据与用量摘要；查看输入/结果仍走原 DATA_READ 证据入口。
     */
    AgentRunHistoryItem: {
      /** Completed At */
      completed_at: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Profile Revision */
      profile_revision: number;
      /** Run Id */
      run_id: string;
      /** Status */
      status: string;
      /** Thread Id */
      thread_id: string;
      usage: components["schemas"]["AgentUsageSummary"];
      /** Writer Stopped */
      writer_stopped: boolean;
    };
    /** AgentRunHistoryPage */
    AgentRunHistoryPage: {
      /** Items */
      items: components["schemas"]["AgentRunHistoryItem"][];
      /** Total */
      total: number;
    };
    /**
     * AgentUsageSummary
     * @description 覆盖率只评价账本覆盖，不表示所有尝试均有供应商usage或已计费。
     */
    AgentUsageSummary: {
      /** Active Seconds Recorded */
      active_seconds_recorded: number;
      /** Budget Tokens */
      budget_tokens: number;
      /**
       * Coverage
       * @enum {string}
       */
      coverage: "unknown" | "partial" | "complete";
      /** Human Wait Seconds */
      human_wait_seconds?: number | null;
      /**
       * Human Wait Status
       * @default unknown
       * @enum {string}
       */
      human_wait_status?: "unknown" | "recorded";
      /**
       * Instrumentation
       * @enum {string}
       */
      instrumentation: "physical_requests" | "not_instrumented";
      /** Model Reservations */
      model_reservations: number;
      /** Recorded Attempts */
      recorded_attempts: number;
      /** Reported Attempts */
      reported_attempts: number;
      /** Reported Input Tokens */
      reported_input_tokens: number | null;
      /** Reported Output Tokens */
      reported_output_tokens: number | null;
      /** Reported Total Tokens */
      reported_total_tokens: number | null;
      /** Tool Reservations */
      tool_reservations: number;
      /** Unknown Usage Attempts */
      unknown_usage_attempts: number;
      /** Wall Complete */
      wall_complete: boolean;
      /** Wall Seconds */
      wall_seconds: number;
    };
    /**
     * AgentUsageView
     * @description 本人运行用量详情，不含输入/结果正文；固定预算来自该run快照。
     */
    AgentUsageView: {
      /** Active Seconds Recorded */
      active_seconds_recorded: number;
      /** Attempts */
      attempts: components["schemas"]["ModelRequestUsageView"][];
      /** Attempts Limit */
      attempts_limit: number;
      /** Attempts Offset */
      attempts_offset: number;
      /** Attempts Total */
      attempts_total: number;
      /** Budget Tokens */
      budget_tokens: number;
      /**
       * Coverage
       * @enum {string}
       */
      coverage: "unknown" | "partial" | "complete";
      /** Fixed Limits */
      fixed_limits: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Human Wait Intervals */
      human_wait_intervals?: components["schemas"]["HumanWaitInterval"][];
      /** Human Wait Seconds */
      human_wait_seconds?: number | null;
      /**
       * Human Wait Status
       * @default unknown
       * @enum {string}
       */
      human_wait_status?: "unknown" | "recorded";
      /**
       * Instrumentation
       * @enum {string}
       */
      instrumentation: "physical_requests" | "not_instrumented";
      /** Model Reservations */
      model_reservations: number;
      /** Notice */
      notice: string;
      /** Recorded Attempts */
      recorded_attempts: number;
      /** Reported Attempts */
      reported_attempts: number;
      /** Reported Input Tokens */
      reported_input_tokens: number | null;
      /** Reported Output Tokens */
      reported_output_tokens: number | null;
      /** Reported Total Tokens */
      reported_total_tokens: number | null;
      /** Run Id */
      run_id: string;
      /** Tool Reservations */
      tool_reservations: number;
      /** Unknown Usage Attempts */
      unknown_usage_attempts: number;
      /** Wall Complete */
      wall_complete: boolean;
      /** Wall Seconds */
      wall_seconds: number;
    };
    /**
     * ApiTraffic
     * @description 本次 API 实例启动以来的 HTTP 完成量、5xx 和平均耗时；SSE 按整个响应计时。
     */
    ApiTraffic: {
      /** Completed Requests */
      completed_requests: number;
      /** Mean Duration Ms */
      mean_duration_ms: number | null;
      /** Server Errors */
      server_errors: number;
      /** Uptime Seconds */
      uptime_seconds: number;
    };
    /**
     * ApplicationBudgets
     * @description 共享实例按数据库时钟执行；deadline与结果上限在接受时固定。
     */
    ApplicationBudgets: {
      /**
       * Burst
       * @default 20
       */
      burst?: number;
      /**
       * Deadline Seconds
       * @default 120
       */
      deadline_seconds?: number;
      /**
       * Max Body Bytes
       * @default 1048576
       */
      max_body_bytes?: number;
      /**
       * Max Concurrent
       * @default 10
       */
      max_concurrent?: number;
      /**
       * Max Result Bytes
       * @default 262144
       */
      max_result_bytes?: number;
      /**
       * Requests Per Minute
       * @default 120
       */
      requests_per_minute?: number;
      /**
       * Token Requests Per Minute
       * @default 30
       */
      token_requests_per_minute?: number;
    };
    /**
     * ApplicationPage
     * @description 有界管理目录。
     */
    ApplicationPage: {
      /** Items */
      items: components["schemas"]["ApplicationView"][];
      /** Total */
      total: number;
    };
    /**
     * ApplicationScope
     * @description 历史scope枚举兼作内部固定能力标识，新请求不接受scope配置。
     * @enum {string}
     */
    ApplicationScope: "policy:execute" | "run:read";
    /**
     * ApplicationView
     * @description 管理侧安全摘要；所有身份均为公开UUID。
     */
    ApplicationView: {
      /** Authz Revision */
      authz_revision: number;
      budgets: components["schemas"]["ApplicationBudgets"];
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Credential Total */
      credential_total: number;
      /** Credentials */
      credentials: components["schemas"]["CredentialView"][];
      /** Description */
      description: string;
      /** Enabled */
      enabled: boolean;
      /** Grants */
      grants: components["schemas"]["GrantView"][];
      /** Id */
      id: string;
      /** Last Used At */
      last_used_at: string | null;
      /** Name */
      name: string;
      /** Owner Id */
      owner_id: string;
      /** Owner Name */
      owner_name: string;
      /** Revision */
      revision: number;
      /** Scopes */
      scopes: components["schemas"]["ApplicationScope"][];
      /** Service Identity Id */
      service_identity_id: string;
    };
    /**
     * ApplyUpdate
     * @description 人机确认时绑定版本、完整摘要以及检查时的执行器代号。
     */
    ApplyUpdate: {
      /** Digest */
      digest: string;
      /**
       * Generation
       * Format: uuid
       */
      generation: string;
      /** Version */
      version: string;
    };
    /**
     * AuthMode
     * @description 仅标识已实现的官方交互。设备码流程不接收浏览器回调或授权码。
     * @enum {string}
     */
    AuthMode: "api_key" | "device_code";
    /**
     * BeatActivity
     * @description 调度器实际使用的 tick 周期、租约时长，以及本进程最后一次确认入队的时间。
     */
    BeatActivity: {
      /** Last Published At */
      last_published_at?: string | null;
      /** Lease Seconds */
      lease_seconds: number;
      /** Tick Interval Seconds */
      tick_interval_seconds: number;
    };
    Body: string;
    /**
     * BotInput
     * @description 完整替换设置，编辑须提交原修订。
     */
    BotInput: {
      /** Agent Revision */
      agent_revision: number;
      /**
       * Agent Uid
       * Format: uuid
       */
      agent_uid: string;
      /** Applications */
      applications?: string[];
      /**
       * Avatar
       * @default 协
       */
      avatar?: string;
      /**
       * Color
       * @default primary
       * @enum {string}
       */
      color?: "primary" | "success" | "info" | "warning";
      description: components["schemas"]["Body"];
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /**
       * External
       * @default false
       */
      external?: boolean;
      /** Name */
      name: string;
      /** Partners */
      partners?: string[];
      /**
       * Revision
       * @default 0
       */
      revision?: number;
      soul_prompt: components["schemas"]["Body"];
    };
    /**
     * BoundedFreshness
     * @description 以固定接受时刻与完整水位之差判断新鲜度。
     */
    BoundedFreshness: {
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "bounded";
      /** Max Age Seconds */
      max_age_seconds: number;
    };
    /**
     * BrokerNodeMetrics
     * @description 接收探针的 Broker 节点已用内存和客户端数；单项不可观测时留空。
     */
    BrokerNodeMetrics: {
      /** Connected Clients */
      connected_clients?: number | null;
      /** Used Memory Bytes */
      used_memory_bytes?: number | null;
    };
    /**
     * Browse
     * @description 分页列出一层或树状目录。
     */
    Browse: {
      /**
       * Limit
       * @default 50
       */
      limit?: number;
      /**
       * Offset
       * @default 0
       */
      offset?: number;
      /**
       * Path
       * @default
       */
      path?: string;
      /**
       * Tree
       * @default false
       */
      tree?: boolean;
    };
    /**
     * Card
     * @description 无凭据及内部提示词的发现卡片。
     */
    Card: {
      /** Authentication */
      authentication: {
        [key: string]: string[];
      };
      /** Capabilities */
      capabilities: {
        [key: string]: boolean;
      };
      /** Defaultinputmodes */
      defaultInputModes: string[];
      /** Defaultoutputmodes */
      defaultOutputModes: string[];
      /** Description */
      description: string;
      /** Name */
      name: string;
      /** Skills */
      skills: {
        [key: string]: string | string[];
      }[];
      /** Url */
      url: string;
      /** Version */
      version: string;
    };
    /**
     * ChangePasswordCommand
     * @description 改密不隐式关闭MFA；成功撤销全部旧会话。
     */
    ChangePasswordCommand: {
      /** Code */
      code?: string | null;
      /** Current Password */
      current_password: string;
      /** New Password */
      new_password: string;
      /** Recovery Code */
      recovery_code?: string | null;
    };
    /**
     * ChangeResponse
     * @description 候选编辑、校验与审核事实。
     */
    ChangeResponse: {
      /** Base Version */
      base_version: number | null;
      /** Bundle */
      bundle: {
        [key: string]: unknown;
      };
      /** Check Report */
      check_report: {
        [key: string]: unknown;
      } | null;
      /** Content Digest */
      content_digest: string;
      /** Id */
      id: string;
      /** Origin */
      origin: string;
      /** Policy Id */
      policy_id: string;
      /** Revision */
      revision: number;
      /** Status */
      status: string;
    };
    /**
     * ChangeStatus
     * @description 只有精确内容的检查和审批才允许发布。
     * @enum {string}
     */
    ChangeStatus: "DRAFT" | "IN_REVIEW" | "APPROVED" | "PUBLISHED" | "ARCHIVED";
    /** ChannelPage */
    ChannelPage: {
      /** Items */
      items: components["schemas"]["ChannelWorkflow"][];
      /** Total */
      total: number;
    };
    /**
     * ChannelTarget
     * @description 渠道中的固定输出；独立目标 ID 用于跳转投递记录。
     */
    ChannelTarget: {
      /** Destination Id */
      destination_id?: string | null;
      /** Id */
      id: string;
      /** Target */
      target: string;
    };
    /** ChannelWorkflow */
    ChannelWorkflow: {
      /** Business */
      business: string;
      /** Destinations */
      destinations: components["schemas"]["ChannelTarget"][];
      /** Paused */
      paused: boolean;
      /** Policy Id */
      policy_id: string;
      /** Policy Name */
      policy_name: string;
      /** Version */
      version: number;
    };
    /**
     * ChatInput
     * @description 任务对话可单独创建或附带完成标准。
     */
    ChatInput: {
      done_means?: components["schemas"]["Body"] | null;
      title: components["schemas"]["Title"];
    };
    /**
     * ChatView
     * @description 逻辑会话身份跨版本稳定。
     */
    ChatView: {
      /** Home */
      home: boolean;
      /** Thread Uid */
      thread_uid: string | null;
      /** Title */
      title: string;
      /** Uid */
      uid: string;
    };
    /**
     * CheckCommand
     * @description 校验输入携带运行证据引用，不接受客户端传来的 passed/report。
     */
    CheckCommand: {
      /** Expected Revision */
      expected_revision: number;
      /** Fixed Sample Runs */
      fixed_sample_runs?: {
        [key: string]: string;
      };
      /** Replay Run Ids */
      replay_run_ids?: string[];
    };
    /**
     * CheckRequirements
     * @description 策略创建时固化的必需检查；默认仅编译，历史证据缺失仍显示 NOT_RUN。
     */
    CheckRequirements: {
      /** Fixed Samples */
      fixed_samples?: components["schemas"]["FixedSample"][];
      /**
       * Fixed Samples Required
       * @default false
       */
      fixed_samples_required?: boolean;
      /**
       * Historical Replay Required
       * @default false
       */
      historical_replay_required?: boolean;
      /**
       * Minimum Replay Coverage
       * @default 1
       */
      minimum_replay_coverage?: number;
      /**
       * Minimum Replay Samples
       * @default 1
       */
      minimum_replay_samples?: number;
    };
    /**
     * CleanupState
     * @description 只对已撤权且不可恢复的空间记录远端清理进度。
     * @enum {string}
     */
    CleanupState: "pending" | "failed" | "cleaned";
    /**
     * CliCheck
     * @description 检查只执行无网络的版本探测。
     */
    CliCheck: {
      /** Guidance */
      guidance: string;
      state: components["schemas"]["CliState"];
      /** Target Version */
      target_version: string | null;
      /** Update Available */
      update_available: boolean;
    };
    /**
     * CliConnect
     * @description 兼容现有 API Key 快速接入。
     */
    CliConnect: {
      /**
       * Api Key
       * Format: password
       */
      api_key: string;
      cli: components["schemas"]["CliId"];
      /** Model Id */
      model_id: string;
      /** Name */
      name: string;
      /** Version */
      version: string;
    };
    /**
     * CliConnection
     * @description 当前租户的 CLI 模型连接，独立于已发布 Agent 固定的修订。
     */
    CliConnection: {
      auth_mode: components["schemas"]["AuthMode"];
      cli: components["schemas"]["CliId"];
      /** Device Available */
      device_available: boolean;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /** Model Id */
      model_id: string;
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /** Version */
      version: string;
    };
    /**
     * CliHealth
     * @description 仅携带白名单生成的提示，不传出外部程序原文。
     */
    CliHealth: {
      /** Guidance */
      guidance: string;
      state: components["schemas"]["CliState"];
    };
    /**
     * CliId
     * @description 稳定的适配器标识，同时作为部署清单的键。
     * @enum {string}
     */
    CliId:
      | "claude"
      | "codex"
      | "gemini"
      | "opencode"
      | "cursor"
      | "aider"
      | "qwen"
      | "kimi"
      | "codebuddy"
      | "iflow"
      | "trae";
    /**
     * CliPage
     * @description 分页连接目录。
     */
    CliPage: {
      /** Items */
      items: components["schemas"]["CliConnection"][];
      /** Total */
      total: number;
    };
    /**
     * CliPreset
     * @description 适配器目录及当前执行环境的非秘密信息。
     */
    CliPreset: {
      /** Auth Modes */
      auth_modes: components["schemas"]["AuthMode"][];
      cli: components["schemas"]["CliId"];
      /** Connectable */
      connectable: boolean;
      /** Credential */
      credential: string | null;
      /** Device Available */
      device_available: boolean;
      /** Device Model */
      device_model: string | null;
      /** Executable */
      executable: string;
      /** Guidance */
      guidance: string;
      /** Login Hint */
      login_hint: string;
      /** Model Hint */
      model_hint?: string | null;
      /** Model Id */
      model_id: string | null;
      /** Name */
      name: string;
      /**
       * Region
       * @enum {string}
       */
      region: "国际" | "中国大陆";
      state: components["schemas"]["CliState"];
      /** Supported Versions */
      supported_versions: string[];
      verification_url: components["schemas"]["VerificationUrl"] | null;
      /** Version */
      version: string | null;
    };
    /**
     * CliProgress
     * @description 更新流的一行。只有最后的 receipt 证明已提交，断流须核验修订。
     */
    CliProgress: {
      /** Error Code */
      error_code?: string | null;
      /** Message */
      message: string;
      receipt?: components["schemas"]["CliReceipt"] | null;
      /** Status */
      status?: number | null;
    };
    /**
     * CliReceipt
     * @description 接入和更新结果。复检失败时保留已提交的修订号。
     */
    CliReceipt: {
      connection: components["schemas"]["CliConnection"];
      /** Guidance */
      guidance: string;
      /** Logs */
      logs: string[];
      /** Profile Id */
      profile_id: string | null;
      state: components["schemas"]["CliState"];
    };
    /**
     * CliRevision
     * @description 写入和付费验证均针对页面确认过的修订。
     */
    CliRevision: {
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * CliRotateKey
     * @description 覆盖已有连接的凭据，验证失败保持原值。
     */
    CliRotateKey: {
      /**
       * Api Key
       * Format: password
       */
      api_key: string;
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * CliState
     * @description 本地发现不推断认证成功，只有实际推理回执可以证明可用。
     * @enum {string}
     */
    CliState:
      | "unknown"
      | "installed"
      | "missing"
      | "unauthenticated"
      | "error"
      | "available"
      | "disabled";
    /**
     * CliTarget
     * @description 只接受连接名称和模型。版本用于确认，不能覆盖服务端选择。
     */
    CliTarget: {
      cli: components["schemas"]["CliId"];
      /** Model Id */
      model_id: string;
      /** Name */
      name: string;
      /** Version */
      version: string;
    };
    /**
     * CliToggle
     * @description 停用后禁止执行和升级，历史修订仍可查询。
     */
    CliToggle: {
      /**
       * Emergency Revoke
       * @default false
       */
      emergency_revoke?: boolean;
      /** Enabled */
      enabled: boolean;
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * CliUpgrade
     * @description 目标须仍为服务端清单中最高的已批准版本。
     */
    CliUpgrade: {
      /** Expected Revision */
      expected_revision: number;
      /** Target Version */
      target_version: string;
    };
    /**
     * Completed
     * @description 单次操作已提交；响应丢失需重新核验。
     */
    Completed: {
      /**
       * Completed
       * @default true
       * @constant
       */
      completed?: true;
    };
    /**
     * CompletionState
     * @description completed 表示本次命令已确认；accepted 不保证异步作业完成。
     * @enum {string}
     */
    CompletionState: "completed" | "accepted" | "unknown";
    /**
     * ComponentKey
     * @description 本页覆盖 API 副本与 Agent 运行的必需组件。
     * @enum {string}
     */
    ComponentKey:
      | "api"
      | "database"
      | "broker"
      | "worker"
      | "beat"
      | "kafka_ingress"
      | "result_delivery"
      | "agent_persistence";
    /**
     * ComponentMetrics
     * @description 同次检查中按组件归属的部署指标。拆分部署的远端进程没有本地样本。
     */
    ComponentMetrics: {
      agent_persistence: components["schemas"]["SdkStorageMetrics"];
      api: components["schemas"]["ApiTraffic"];
      beat: components["schemas"]["RoleObservation"] | null;
      broker: components["schemas"]["BrokerNodeMetrics"];
      database: components["schemas"]["DatabasePoolMetrics"];
      kafka_ingress?: components["schemas"]["RoleObservation"] | null;
      result_delivery?: components["schemas"]["RoleObservation"] | null;
      worker: components["schemas"]["RoleObservation"] | null;
    };
    /**
     * ComponentState
     * @description 状态来自当前检查；独立部署的远端角色单独标记为无法观测。
     * @enum {string}
     */
    ComponentState:
      | "ready"
      | "standby"
      | "starting"
      | "unavailable"
      | "unobserved"
      | "needs_initialization"
      | "inconsistent";
    /**
     * ComponentStatusReport
     * @description 一次检查的结果；checked_at 是带 UTC 时区的完成时间。
     */
    ComponentStatusReport: {
      /**
       * Checked At
       * Format: date-time
       */
      checked_at: string;
      /** Components */
      components: components["schemas"]["SystemComponentStatus"][];
      metrics?: components["schemas"]["ComponentMetrics"] | null;
      /** Queues */
      queues: components["schemas"]["QueueDepth"][];
    };
    /**
     * ConfigurationStorage
     * @description 配置正文、不可变版本和审计统一保存于MySQL。
     * @enum {string}
     */
    ConfigurationStorage: "mysql";
    /**
     * ConfigureAdministrator
     * @description 用户选择首次管理员的账号和密码；租户及权限由服务端决定。
     */
    ConfigureAdministrator: {
      /**
       * Password
       * Format: password
       */
      password: string;
      /** Username */
      username: string;
    };
    /**
     * ConfirmEnrollmentCommand
     * @description 只确认当前会话发起的绑定。
     */
    ConfirmEnrollmentCommand: {
      /** Code */
      code: string;
      /** Enrollment Id */
      enrollment_id: string;
    };
    /**
     * ConnectionConfig
     * @description 非秘密连接参数；超时单位秒，池额度为每个进程的分配值。
     *
     *     SQL Server 使用与其他 SQL 来源相同的 host/port/database 和池参数，
     *     连接驱动及 ODBC TLS 选项由服务端固定，凭据不进入此模型。
     *
     *     doris_version 固定连接声明的主版本；旧配置未声明时必须省略序列化字段，
     *     避免添加 null 改写历史快照摘要、池身份或已保存执行回执的输入指纹。
     */
    ConnectionConfig: {
      /** Base Url */
      base_url?: string | null;
      /** Ca File */
      ca_file?: string | null;
      /**
       * Connect Timeout Seconds
       * @default 5
       */
      connect_timeout_seconds?: number;
      /** Database */
      database?: string | null;
      /**
       * Doris Version
       * @description Doris 主版本2或4；旧未声明配置保持缺省，不推断实际源版本
       */
      doris_version?: (2 | 4) | null;
      /**
       * Drain Timeout Seconds
       * @default 30
       */
      drain_timeout_seconds?: number;
      /** Host */
      host?: string | null;
      /** Http Max Connections */
      http_max_connections?: number | null;
      /** Http Max Keepalive Connections */
      http_max_keepalive_connections?: number | null;
      /** Kafka Bootstrap Servers */
      kafka_bootstrap_servers?: string[];
      /**
       * Kafka Sasl Mechanism
       * @default PLAIN
       * @enum {string}
       */
      kafka_sasl_mechanism?: "PLAIN" | "SCRAM-SHA-256" | "SCRAM-SHA-512";
      /**
       * Kafka Security Protocol
       * @default PLAINTEXT
       * @enum {string}
       */
      kafka_security_protocol?:
        | "PLAINTEXT"
        | "SSL"
        | "SASL_PLAINTEXT"
        | "SASL_SSL";
      /**
       * Keepalive Expiry Seconds
       * @default 5
       */
      keepalive_expiry_seconds?: number;
      /**
       * Max Overflow
       * @default 0
       */
      max_overflow?: number;
      /**
       * Pool Pre Ping
       * @default true
       */
      pool_pre_ping?: boolean;
      /**
       * Pool Recycle Seconds
       * @default 1800
       */
      pool_recycle_seconds?: number;
      /**
       * Pool Size
       * @default 5
       */
      pool_size?: number;
      /**
       * Pool Timeout Seconds
       * @default 5
       */
      pool_timeout_seconds?: number;
      /**
       * Port
       * @default 3306
       */
      port?: number;
      /**
       * Read Timeout Seconds
       * @default 10
       */
      read_timeout_seconds?: number;
      /**
       * Redis Database
       * @default 0
       */
      redis_database?: number;
      /**
       * Source Max Concurrency
       * @default 200
       */
      source_max_concurrency?: number;
      /**
       * Source Max Connections
       * @default 200
       */
      source_max_connections?: number;
      /**
       * Tls
       * @default true
       */
      tls?: boolean;
      /** Write Timeout Seconds */
      write_timeout_seconds?: number | null;
    };
    /**
     * ConnectionProbeResult
     * @description 仅明确完成的真实探测可返回PASSED。
     */
    ConnectionProbeResult: {
      /** Elapsed Ms */
      elapsed_ms: number;
      /**
       * Status
       * @constant
       */
      status: "PASSED";
    };
    /**
     * ConnectionStateCommand
     * @description 停用会阻止后续池借用，已运行 I/O 尽力排空。
     */
    ConnectionStateCommand: {
      /** Enabled */
      enabled: boolean;
    };
    /**
     * ConsoleSetupStatus
     * @description required 表示等待网页创建，pending 表示等待运维配置，complete 包含历史安装。
     */
    ConsoleSetupStatus: {
      /** Password Min Length */
      password_min_length: number;
      /**
       * State
       * @enum {string}
       */
      state: "required" | "pending" | "complete";
    };
    /**
     * ConstantFeatureTime
     * @description 没有绑定的纯常量；所有来源时间保持空。
     */
    ConstantFeatureTime: {
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "constant";
    };
    /**
     * ConstantFreshness
     * @description 只允许无输入的常量，无来源时间可伪造。
     */
    ConstantFreshness: {
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "not_applicable";
    };
    /**
     * ConsumerRuntimeStatus
     * @description 启用配置与消费进程的短期观测分开表示。
     * @enum {string}
     */
    ConsumerRuntimeStatus: "STOPPED" | "RUNNING" | "ERROR" | "UNKNOWN";
    /**
     * CopyAgentCommand
     * @description 明确来源修订与摘要；复制产生新的未发布、停用 Profile。
     */
    CopyAgentCommand: {
      /** Expected Source Digest */
      expected_source_digest: string;
      /** Name */
      name: string;
      /** Source Revision */
      source_revision: number;
      /**
       * Visibility
       * @default private
       * @enum {string}
       */
      visibility?: "private" | "tenant";
    };
    /**
     * CreateAccount
     * @description 管理员开通待激活人工账号；不设置共享初始密码。
     */
    CreateAccount: {
      /** Display Name */
      display_name: string;
      /**
       * Is Admin
       * @default false
       */
      is_admin?: boolean;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      /** Username */
      username: string;
    };
    /**
     * CreateAgentCommand
     * @description 创建未发布草稿，必填字段留待发布校验。
     */
    CreateAgentCommand: {
      config?: components["schemas"]["AgentConfig"];
      /**
       * Description
       * @default
       */
      description?: string;
      /** Name */
      name: string;
      /**
       * Visibility
       * @default tenant
       * @enum {string}
       */
      visibility?: "private" | "tenant";
    };
    /**
     * CreateApplication
     * @description 创建应用和独占service主体，operation_id只可消费一次。
     */
    CreateApplication: {
      /**
       * Description
       * @default
       */
      description?: string;
      /** Name */
      name: string;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      /** Owner Id */
      owner_id?: string | null;
    };
    /**
     * CreateArticle
     * @description 一条核准答复及其问题、其他问法和来源。
     */
    CreateArticle: {
      /** Aliases */
      aliases?: string[];
      /** Answer */
      answer: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Question */
      question: string;
      /**
       * Source
       * @default
       */
      source?: string;
    };
    /**
     * CreateBase
     * @description 创建知识库的名称、简介和启用状态。
     */
    CreateBase: {
      /**
       * Description
       * @default
       */
      description?: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Name */
      name: string;
    };
    /**
     * CreateChangeCommand
     * @description 创建候选时明确基线；None 表示首次发布。
     */
    CreateChangeCommand: {
      /** Base Version */
      base_version?: number | null;
      /** Bundle */
      bundle: {
        [key: string]: unknown;
      };
    };
    /**
     * CreateConnectionCommand
     * @description 登记固定地址、预算和凭据；模型侧不持有此能力。
     */
    CreateConnectionCommand: {
      config: components["schemas"]["ConnectionConfig"];
      credential?: components["schemas"]["CredentialInput"] | null;
      /**
       * Kind
       * @enum {string}
       */
      kind:
        | "sql"
        | "doris"
        | "postgresql"
        | "sqlserver"
        | "clickhouse"
        | "starrocks"
        | "http"
        | "redis"
        | "kafka";
      /** Name */
      name: string;
    };
    /** CreateDestinationCommand */
    CreateDestinationCommand: {
      configuration: components["schemas"]["DestinationConfiguration"];
      /**
       * Description
       * @default
       */
      description?: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Name */
      name: string;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
    };
    /** CreateDirectTopicCommand */
    CreateDirectTopicCommand: {
      connection: components["schemas"]["KafkaConnectionInput"];
      /** Consumer Group */
      consumer_group: string;
      /**
       * Enabled
       * @default false
       */
      enabled?: boolean;
      initial_position: components["schemas"]["InitialPosition"];
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      /** Routes */
      routes: components["schemas"]["PreviewMessageRoute"][];
      /** Topic */
      topic: string;
    };
    /**
     * CreateIdentityCommand
     * @description 由租户管理员创建的用户或服务身份，不接受跨租户目标。
     */
    CreateIdentityCommand: {
      /**
       * Kind
       * @default human
       */
      kind?: string;
      /** Password */
      password?: string | null;
      /** Permissions */
      permissions: components["schemas"]["Permission"][];
      /** Username */
      username: string;
    };
    /**
     * CreateKafkaTriggerCommand
     * @description 新增显式绑定；首次 Topic 订阅必须选择消费起点，既有订阅不重置。
     */
    CreateKafkaTriggerCommand: {
      /** Connection Id */
      connection_id: string;
      /** Connection Revision */
      connection_revision: number;
      /** Consumer Group */
      consumer_group?: string | null;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      initial_position?: components["schemas"]["InitialPosition"] | null;
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Name */
      name: string;
      /** Policy Id */
      policy_id: string;
      routing_rule?: components["schemas"]["MessageRoutingRule"] | null;
      /** Topic */
      topic: string;
    };
    /**
     * CreatePolicyCommand
     * @description 业务域可复用；未传执行场景码时为新流程生成独立标识。
     */
    CreatePolicyCommand: {
      business_domain?: components["schemas"]["WorkflowBusinessDomain"] | null;
      check_requirements?: components["schemas"]["CheckRequirements"];
      /**
       * Description
       * @default
       */
      description?: string;
      /** Name */
      name: string;
      /** Scenario */
      scenario?: string | null;
    };
    /**
     * CreateScheduleCommand
     * @description 创建独立计划；可选幂等键仅用于此次创建，不进入计划定义及后续修订。
     */
    CreateScheduleCommand: {
      /** Cron Expression */
      cron_expression?: string | null;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Idempotency Key */
      idempotency_key?: string | null;
      /** Interval Seconds */
      interval_seconds?: number | null;
      /**
       * Max Attempts
       * @default 3
       */
      max_attempts?: number;
      /** Name */
      name: string;
      parameters: components["schemas"]["ScheduleParameters"];
      /**
       * Schedule Type
       * @enum {string}
       */
      schedule_type: "interval" | "cron";
      /**
       * Target Kind
       * @enum {string}
       */
      target_kind:
        | "RULE_EVALUATION"
        | "DATA_SCAN"
        | "AGENT_ANALYSIS"
        | "REPLAY";
      /**
       * Timeout Seconds
       * @default 120
       */
      timeout_seconds?: number;
      /**
       * Timezone
       * @default UTC
       */
      timezone?: string;
      /**
       * Version Mode
       * @default active
       * @enum {string}
       */
      version_mode?: "active" | "fixed";
    };
    /**
     * CreateSkillCommand
     * @description Skill 内容以 MySQL 为权威，文件只作为执行时的视图。
     */
    CreateSkillCommand: {
      /** Content */
      content: string;
      /**
       * Description
       * @default
       */
      description?: string;
      /** Files */
      files?: components["schemas"]["SkillTextFile"][];
      /** Name */
      name: string;
    };
    /**
     * CreateThreadCommand
     * @description 会话归属来自可信身份；可选创建键用于响应丢失后的同请求核验。
     */
    CreateThreadCommand: {
      /** Debug Revision */
      debug_revision?: number | null;
      /** Idempotency Key */
      idempotency_key?: string | null;
      policy_context?: components["schemas"]["AgentPolicyContext"] | null;
      /** Policy Id */
      policy_id?: string | null;
      /** Profile Id */
      profile_id: string;
      /** Published Revision */
      published_revision?: number | null;
      /**
       * Title
       * @default 新会话
       */
      title?: string;
    };
    /**
     * CreateTopicRoutesCommand
     * @description 同一 Topic 的多条路由原子创建；同一 Workflow 的多个条件通过 ANY 合并。
     */
    CreateTopicRoutesCommand: {
      /** Routes */
      routes: components["schemas"]["CreateKafkaTriggerCommand"][];
    };
    /**
     * CreateWorkflowTrigger
     * @description 绑定不可变；需要换Workflow或应用时创建新的实例，避免旧回执换归属。
     */
    CreateWorkflowTrigger: {
      /**
       * Application Id
       * Format: uuid
       */
      application_id: string;
      /**
       * Description
       * @default
       */
      description?: string;
      /**
       * Enabled
       * @default false
       */
      enabled?: boolean;
      /**
       * Kind
       * @enum {string}
       */
      kind: "HTTP" | "WEBSOCKET";
      /** Name */
      name: string;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      /**
       * Policy Id
       * Format: uuid
       */
      policy_id: string;
    };
    /**
     * CredentialInput
     * @description 此模型只用于写入，禁止直接用作连接 API 响应。
     */
    CredentialInput: {
      /** Headers */
      headers?: {
        [key: string]: string;
      };
      /**
       * Password
       * @default
       */
      password?: string;
      /**
       * Username
       * @default
       */
      username?: string;
    };
    /**
     * CredentialIssued
     * @description 只在提交成功的首次签发交付；未知响应通过元数据核验。
     */
    CredentialIssued: {
      /** Client Id */
      client_id: string;
      /** Client Secret */
      client_secret: string;
      credential: components["schemas"]["CredentialView"];
      /** Expires At */
      expires_at: string | null;
    };
    /**
     * CredentialPage
     * @description 无秘密的同应用凭据历史分页。
     */
    CredentialPage: {
      /** Items */
      items: components["schemas"]["CredentialView"][];
      /** Total */
      total: number;
    };
    /**
     * CredentialView
     * @description 可重复读取的凭据元数据，永不包含秘密或摘要。
     */
    CredentialView: {
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Enabled */
      enabled: boolean;
      /** Expires At */
      expires_at: string | null;
      /** Fingerprint */
      fingerprint: string;
      /** Id */
      id: string;
      /** Last Used At */
      last_used_at: string | null;
      /** Name */
      name: string;
      /** Revoked At */
      revoked_at: string | null;
    };
    /**
     * CsrfView
     * @description 仅发送到可信同源的CSRF令牌。
     */
    CsrfView: {
      /** Csrf Token */
      csrf_token: string;
      /** Has Refresh Cookie */
      has_refresh_cookie: boolean;
    };
    /**
     * DatabaseExecutionBinding
     * @description 显式选择数据库账号权限；局部协议不改变旧 Doris 绑定和历史 Profile。
     *
     *     固定连接修订只决定端点与默认命名空间，不维护库表列许可。预算仅限制
     *     返回结果和执行时间，max_rows 不限制 DML 实际影响行数。
     */
    DatabaseExecutionBinding: {
      /**
       * Access Mode
       * @constant
       */
      access_mode: "database_account";
      /**
       * Binding Protocol Version
       * @constant
       */
      binding_protocol_version: 1;
      /** Connection Id */
      connection_id: string;
      /**
       * Max Rows
       * @description 账号工具允许返回的行数；调用未指定时仍默认1000行，实际结果受返回字节预算约束
       * @default 1000
       */
      max_rows?: number;
      /** Revision */
      revision: number;
      /**
       * Timeout Ms
       * @default 30000
       */
      timeout_ms?: number;
    };
    /**
     * DatabaseExecutionReceiptPage
     * @description 回执列表及私人运行内总数。
     */
    DatabaseExecutionReceiptPage: {
      /** Items */
      items: components["schemas"]["DatabaseExecutionReceiptSummary"][];
      /** Total */
      total: number;
    };
    /**
     * DatabaseExecutionReceiptSummary
     * @description 私人回执摘要；列表不选择或反序列化完整结果 JSON。
     */
    DatabaseExecutionReceiptSummary: {
      completion_state: components["schemas"]["CompletionState"];
      /** Connection Id */
      connection_id: string;
      /** Connection Revision */
      connection_revision: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Execution Id */
      execution_id: string;
      /** Observed At */
      observed_at: string | null;
      /** Run Id */
      run_id: string;
      /** Source Error Code */
      source_error_code: number | null;
      status: components["schemas"]["ExecutionReceiptStatus"];
    };
    /**
     * DatabaseExecutionReceiptView
     * @description 私人回执详情；不含令牌、指纹、SQL/参数或秘密正文。
     */
    DatabaseExecutionReceiptView: {
      completion_state: components["schemas"]["CompletionState"];
      /** Connection Id */
      connection_id: string;
      /** Connection Revision */
      connection_revision: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Execution Id */
      execution_id: string;
      /** Observed At */
      observed_at: string | null;
      result: components["schemas"]["SqlExecutionResult"] | null;
      /** Run Id */
      run_id: string;
      /** Source Error Code */
      source_error_code: number | null;
      status: components["schemas"]["ExecutionReceiptStatus"];
    };
    /**
     * DatabasePoolMetrics
     * @description 当前进程业务连接池的快照；capacity 包含允许的临时连接，无固定上限时留空。
     */
    DatabasePoolMetrics: {
      /** Capacity */
      capacity?: number | null;
      /** Checked Out */
      checked_out?: number | null;
      /** Idle */
      idle?: number | null;
    };
    /**
     * DatabaseResourceItem
     * @description 连接选择器的非秘密事实；can_execute 不保证源端授予任意 SQL 权限。
     */
    DatabaseResourceItem: {
      /** Can Execute */
      can_execute: boolean;
      /** Connection Id */
      connection_id: string;
      /** Default Database */
      default_database: string | null;
      /** Deleted */
      deleted: boolean;
      /** Doris Version */
      doris_version?: (2 | 4) | null;
      /** Enabled */
      enabled: boolean;
      /**
       * Kind
       * @enum {string}
       */
      kind: "sql" | "doris";
      /** Name */
      name: string;
      /** Revision */
      revision: number;
    };
    /**
     * DatabaseResourcePage
     * @description 分页仅返回登记连接，不加载凭据、表列矩阵或探测外部数据库。
     */
    DatabaseResourcePage: {
      /** Items */
      items: components["schemas"]["DatabaseResourceItem"][];
      /** Total */
      total: number;
    };
    /**
     * DataOperation
     * @description 发布时冻结的参数化只读取数操作，输出路径从 rows 或 HTTP JSON 提取。
     */
    DataOperation: {
      /**
       * Connection Ref
       * @description 当前候选 connections 中的别名；不是连接UUID、数据库名或表名。先读取候选核对，缺失时须显式授权绑定
       */
      connection_ref: string;
      /**
       * Features
       * @description 键集合必须与 outputs 完全一致；外部数据声明真实 source 时间路径，禁止伪造来源时间
       */
      features?: {
        [key: string]: components["schemas"]["FeatureDefinition"];
      };
      /** Input Schema */
      input_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Max Bytes
       * @default 1048576
       */
      max_bytes?: number;
      /**
       * Max Rows
       * @default 1000
       */
      max_rows?: number;
      /**
       * Method
       * @default GET
       * @enum {string}
       */
      method?: "GET" | "POST";
      /** Output Schema */
      output_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Outputs
       * @description 命名输出到原始响应路径的映射；每个键必须在 features 中有且仅有一份声明
       */
      outputs?: {
        [key: string]: string;
      };
      /** Path */
      path?: string | null;
      quality?: components["schemas"]["QualityPolicy"];
      /** Query */
      query?: string | null;
      /**
       * Read Only
       * @default true
       * @constant
       */
      read_only?: true;
      /**
       * Revision
       * @default 1
       */
      revision?: number;
      /**
       * Time Parameters
       * @description 滚动窗口须绑定对应特征的 window_start/window_end 参数；运行时注入带时区ISO日期时间字符串，input_schema应声明string，SQL须显式转换到来源列的时间口径并消费参数，不用模型猜测当前时间
       */
      time_parameters?: {
        [key: string]: components["schemas"]["TemporalParameter"];
      };
      /**
       * Timeout Seconds
       * @default 10
       */
      timeout_seconds?: number;
    };
    /**
     * DeleteAgentCommand
     * @description 按所见配置修订软删除Profile，不重写历史或释放writer。
     */
    DeleteAgentCommand: {
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * DeleteAssetCommand
     * @description 三类资产共享删除CAS，正文修订和凭据保留。
     */
    DeleteAssetCommand: {
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * DeleteConnectionCommand
     * @description 只软删除登记，不删除历史修订；原因进入审计。
     */
    DeleteConnectionCommand: {
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * DeletePolicyCommand
     * @description 确认删除只保护所见生效指针；null必须显式提供，不伪造策略revision。
     */
    DeletePolicyCommand: {
      /** Expected Active Version */
      expected_active_version: number | null;
      /** Reason */
      reason: string;
    };
    /**
     * DeliveryAttemptResponse
     * @description 逐次安全确认信息，不返回租约令牌。
     */
    DeliveryAttemptResponse: {
      /** Attempt */
      attempt: number;
      /** Ended At */
      ended_at: string | null;
      /** Error Code */
      error_code: string | null;
      /** Id */
      id: string;
      /** Receipt */
      receipt: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Started At
       * Format: date-time
       */
      started_at: string;
      /** Status */
      status: string;
    };
    /**
     * DeliveryDetail
     * @description 固定映射和事件可能含源字段，详情必须同时具有data.read。
     */
    DeliveryDetail: {
      /** Attempt */
      attempt: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Event Id */
      event_id: string;
      /** Expires At */
      expires_at: string | null;
      /** Id */
      id: string;
      /** Kind */
      kind: string;
      /** Max Attempts */
      max_attempts: number;
      /** Message Preview */
      message_preview?: string | null;
      /**
       * Next Attempt At
       * Format: date-time
       */
      next_attempt_at: string;
      /** Output Id */
      output_id: string;
      /** Payload */
      payload: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Payload Digest */
      payload_digest: string;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Name */
      policy_name?: string | null;
      /** Policy Version */
      policy_version: number | null;
      /** Redis Command */
      redis_command: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Run Id */
      run_id: string;
      /** Send Time */
      send_time?: string | null;
      /** Sent At */
      sent_at: string | null;
      status: components["schemas"]["DeliveryStatus"];
      /** Target */
      target: {
        [key: string]: components["schemas"]["JsonValue"];
      };
    };
    /**
     * DeliveryStatus
     * @description 结果计算成功与外部发送成功独立；UNKNOWN保留可能已发送事实。
     * @enum {string}
     */
    DeliveryStatus:
      | "PENDING"
      | "SENDING"
      | "RETRY_WAIT"
      | "SENT"
      | "FAILED"
      | "UNKNOWN"
      | "EXPIRED";
    /**
     * DeliverySummary
     * @description 基础状态可按read读取；有界消息预览额外要求data.read。
     */
    DeliverySummary: {
      /** Attempt */
      attempt: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Event Id */
      event_id: string;
      /** Expires At */
      expires_at: string | null;
      /** Id */
      id: string;
      /** Kind */
      kind: string;
      /** Max Attempts */
      max_attempts: number;
      /** Message Preview */
      message_preview?: string | null;
      /**
       * Next Attempt At
       * Format: date-time
       */
      next_attempt_at: string;
      /** Output Id */
      output_id: string;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Name */
      policy_name?: string | null;
      /** Policy Version */
      policy_version: number | null;
      /** Run Id */
      run_id: string;
      /** Send Time */
      send_time?: string | null;
      /** Sent At */
      sent_at: string | null;
      status: components["schemas"]["DeliveryStatus"];
    };
    /**
     * DerivedFeatureTime
     * @description 保守使用全部绑定作为来源，不用表达式字符串扫描推断依赖。
     */
    DerivedFeatureTime: {
      /** From Bindings */
      from_bindings: string[];
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "derived";
    };
    /** DestinationAuth */
    DestinationAuth: {
      /**
       * Header Name
       * @default X-API-Key
       */
      header_name?: string;
      /**
       * Mode
       * @enum {string}
       */
      mode: "none" | "basic" | "bearer" | "header";
      /**
       * Password
       * @default
       */
      password?: string;
      /**
       * Token
       * @default
       */
      token?: string;
      /**
       * Username
       * @default
       */
      username?: string;
    };
    /** DestinationConfiguration */
    DestinationConfiguration: {
      auth?: components["schemas"]["DestinationAuth"] | null;
      kafka?: components["schemas"]["KafkaConnectionInput"] | null;
      /**
       * Kind
       * @enum {string}
       */
      kind: "kafka" | "http" | "websocket";
      /**
       * Max Attempts
       * @default 5
       */
      max_attempts?: number;
      /**
       * Max Bytes
       * @default 1048576
       */
      max_bytes?: number;
      /**
       * Retry Deadline Seconds
       * @default 86400
       */
      retry_deadline_seconds?: number;
      /**
       * Timeout Seconds
       * @default 10
       */
      timeout_seconds?: number;
      /** Topic */
      topic?: string | null;
      /** Url */
      url?: string | null;
    };
    /** DestinationDeleteCommand */
    DestinationDeleteCommand: {
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * DestinationHistoryEntry
     * @description 只投影审计身份名称与公开操作信息，时间明确规范为 UTC。
     */
    DestinationHistoryEntry: {
      /** Action */
      action: string;
      /** Actor */
      actor: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Payload */
      payload: {
        [key: string]: components["schemas"]["JsonValue"];
      };
    };
    /** DestinationHistoryPage */
    DestinationHistoryPage: {
      /** Items */
      items: components["schemas"]["DestinationHistoryEntry"][];
      /** Total */
      total: number;
    };
    /** DestinationResponse */
    DestinationResponse: {
      /** Active Version */
      active_version: number;
      /** Authentication Configured */
      authentication_configured: boolean;
      /** Configuration */
      configuration: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Deleted At */
      deleted_at: string | null;
      /** Description */
      description: string;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /**
       * Kind
       * @enum {string}
       */
      kind: "kafka" | "http" | "websocket";
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /**
       * Updated At
       * Format: date-time
       */
      updated_at: string;
    };
    /** DestinationStateCommand */
    DestinationStateCommand: {
      /** Enabled */
      enabled: boolean;
      /** Expected Revision */
      expected_revision: number;
    };
    /** DirectTopicConfigurationResponse */
    DirectTopicConfigurationResponse: {
      /** Routes */
      routes: components["schemas"]["KafkaTriggerResponse"][];
      source: components["schemas"]["DirectTopicConnectionResponse"];
    };
    /** DirectTopicConnectionResponse */
    DirectTopicConnectionResponse: {
      /** Authentication Configured */
      authentication_configured: boolean;
      /** Bootstrap Servers */
      bootstrap_servers: string[];
      /** Connection Id */
      connection_id: string;
      /** Connection Revision */
      connection_revision: number;
      /** Consumer Group */
      consumer_group: string;
      /** Enabled Routes */
      enabled_routes: number;
      /** Has Consumed */
      has_consumed: boolean;
      initial_position: components["schemas"]["InitialPosition"];
      /** Sasl Mechanism */
      sasl_mechanism: string;
      /** Security Protocol */
      security_protocol: string;
      /** Subscription Id */
      subscription_id: string;
      /** Subscription Revision */
      subscription_revision: number;
      /** Topic */
      topic: string;
    };
    /**
     * DisableFactorCommand
     * @description 解绑须验证当前密码，并提供原验证器动态码或一个未使用的恢复码。
     */
    DisableFactorCommand: {
      /** Code */
      code?: string | null;
      /** Password */
      password: string;
      /** Recovery Code */
      recovery_code?: string | null;
    } & (
      | {
          code: string;
        }
      | {
          recovery_code: string;
        }
    );
    /**
     * DiscoveredMCPTool
     * @description 仅投影获准的工具名称、说明和参数结构，不执行远端指令。
     */
    DiscoveredMCPTool: {
      /** Description */
      description: string;
      /** Inputschema */
      inputSchema: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Name */
      name: string;
    };
    /**
     * Dispatch
     * @description 浏览器生成幂等键，工具入口从运行及调用标识推导。
     */
    Dispatch: {
      content: components["schemas"]["Body"];
      /**
       * Kind
       * @enum {string}
       */
      kind: "handoff" | "question";
      /**
       * Request Id
       * Format: uuid
       */
      request_id: string;
      /**
       * Target
       * Format: uuid
       */
      target: string;
    };
    /**
     * Document
     * @description 只接收本地 UTF-8 文本。路径只用于库内目标，不能传地址或服务端文件。
     */
    Document: {
      /** Content */
      content: string;
      /** Filename */
      filename: string;
      /**
       * Path
       * @default
       */
      path?: string;
    };
    /**
     * DorisBinding
     * @description Profile 的固定引用；真实授权还必须与管理员配置的 Grant 取交集。
     */
    DorisBinding: {
      /**
       * Catalog
       * @default internal
       * @constant
       */
      catalog?: "internal";
      /** Connection Id */
      connection_id: string;
      /** Database */
      database: string;
      /**
       * Max Rows
       * @default 1000
       */
      max_rows?: number;
      /** Revision */
      revision: number;
      /** Tables */
      tables: string[];
      /**
       * Timeout Ms
       * @default 30000
       */
      timeout_ms?: number;
    };
    /**
     * DorisGrantCommand
     * @description 管理员确认源端租户隔离后授予能力；普通 Profile 编辑不能扩大本授权。
     */
    DorisGrantCommand: {
      /** Database */
      database: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /**
       * Source Isolation
       * @enum {string}
       */
      source_isolation: "tenant_database" | "tenant_views";
      /** Tables */
      tables: {
        [key: string]: string[];
      };
    };
    /**
     * EnrollmentCommand
     * @description 受限绑定会话须提供当前密码。本机完整管理员会话可以直接开始首次绑定。
     */
    EnrollmentCommand: {
      /** Password */
      password?: string | null;
    };
    /**
     * EnrollmentView
     * @description 秘密只在创建待绑定请求时显示，不允许后续读取。
     */
    EnrollmentView: {
      /** Enrollment Id */
      enrollment_id: string;
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
      /** Otpauth Uri */
      otpauth_uri: string;
      /** Secret */
      secret: string;
    };
    /**
     * Entry
     * @description 目录成员，名称从通过校验的 URI 提取。
     */
    Entry: {
      /**
       * Abstract
       * @default
       */
      abstract?: string;
      /** Directory */
      directory: boolean;
      /** Uri */
      uri: string;
    };
    /**
     * EvaluationCommand
     * @description 新评估必须有独立业务编号，事件时间含时区；data 保留原始业务输入。
     */
    EvaluationCommand: {
      /** Business Id */
      business_id: string;
      /** Data */
      data: {
        [key: string]: unknown;
      };
      /**
       * Event Time
       * Format: date-time
       */
      event_time: string;
      /** Request Id */
      request_id: string;
      /** Scenario */
      scenario: string;
      /** Subject Id */
      subject_id: string;
    };
    /**
     * EvaluationPage
     * @description 所有筛选和计数均限定同应用。
     */
    EvaluationPage: {
      /** Items */
      items: components["schemas"]["EvaluationSummary"][];
      /** Total */
      total: number;
    };
    /**
     * EvaluationSummary
     * @description POST与列表均仅投影状态事实，不加载输入和完整结果。
     */
    EvaluationSummary: {
      /** Business Id */
      business_id: string | null;
      /** Completed At */
      completed_at: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /**
       * Deadline
       * Format: date-time
       */
      deadline: string;
      /** Policy Id */
      policy_id: string;
      /** Policy Version */
      policy_version: number;
      /** Request Id */
      request_id: string;
      /** Result Url */
      result_url: string;
      /** Run Id */
      run_id: string;
      /** Status */
      status: string;
    };
    /**
     * ExecutionColumn
     * @description 公共驱动无法保证精确类型时标记 unknown。
     */
    ExecutionColumn: {
      /** Name */
      name: string;
      /**
       * Type
       * @default unknown
       */
      type?: string;
    };
    /**
     * ExecutionReceiptStatus
     * @description 预留是未确认事实；未知允许原发送者补充确定观察。
     * @enum {string}
     */
    ExecutionReceiptStatus:
      | "PENDING"
      | "COMPLETED"
      | "REJECTED"
      | "OUTCOME_UNKNOWN";
    /**
     * ExecutionResultKind
     * @description 由驱动是否返回列判断结果类型，空结果集仍为 rows。
     * @enum {string}
     */
    ExecutionResultKind: "rows" | "command";
    /**
     * ExpectedRevision
     * @description 调用方上次读取的资源或条目修订，用于乐观并发控制。
     */
    ExpectedRevision: {
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * ExternalError
     * @description 运行错误只公开稳定分类，不透传内部异常或SQL。
     */
    ExternalError: {
      /** Code */
      code: string;
      /** Message */
      message: string;
    };
    /**
     * ExternalEvaluationCommand
     * @description 路径固定策略，正文只携带业务输入。
     */
    ExternalEvaluationCommand: {
      /** Business Id */
      business_id: string;
      /** Data */
      data: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Event Time
       * Format: date-time
       */
      event_time: string;
      /** Request Id */
      request_id: string;
      /** Subject Id */
      subject_id: string;
    };
    /**
     * ExternalEvaluationResult
     * @description 本次请求追踪与固定运行事实分开，成功结果按字段交集重建。
     */
    ExternalEvaluationResult: {
      /** Business Id */
      business_id: string | null;
      /** Completed At */
      completed_at: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /**
       * Deadline
       * Format: date-time
       */
      deadline: string;
      error: components["schemas"]["ExternalError"] | null;
      /** Policy Id */
      policy_id: string;
      /** Policy Version */
      policy_version: number;
      /** Request Id */
      request_id: string;
      /** Result */
      result: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Result Url */
      result_url: string;
      /** Run Id */
      run_id: string;
      /** Status */
      status: string;
      /** Trace Id */
      trace_id: string | null;
    };
    /**
     * FeatureDefinition
     * @description 一个命名输出的类型、量纲、统计口径与质量政策。
     */
    FeatureDefinition: {
      /** Freshness */
      freshness:
        | components["schemas"]["BoundedFreshness"]
        | components["schemas"]["ConstantFreshness"];
      /**
       * Missing
       * @enum {string}
       */
      missing: "fail" | "allow_null";
      /** Temporal */
      temporal:
        | components["schemas"]["SourceFeatureTime"]
        | components["schemas"]["DerivedFeatureTime"]
        | components["schemas"]["ConstantFeatureTime"];
      /** Unit */
      unit: string;
      /** Value Schema */
      value_schema: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Window */
      window:
        | components["schemas"]["NoWindow"]
        | components["schemas"]["RollingWindow"];
    };
    /**
     * Find
     * @description 语义检索或按名称查找，路径模式不接受用户通配符。
     */
    Find: {
      /**
       * Limit
       * @default 10
       */
      limit?: number;
      /**
       * Mode
       * @default semantic
       * @enum {string}
       */
      mode?: "semantic" | "path";
      /** Query */
      query: string;
    };
    /**
     * FixedSample
     * @description 固定样例由策略配置管理，期望业务输出不从模拟结果反向自动填充。
     */
    FixedSample: {
      /** Expected Result */
      expected_result: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Id */
      id: string;
      /** Inputs */
      inputs: {
        [key: string]: components["schemas"]["JsonValue"];
      };
    };
    /**
     * GovernedExecutionOptions
     * @description v4 可增加内置工具中断，不能移除发布及全部 MCP 的强制中断。
     */
    GovernedExecutionOptions: {
      /** Interrupt Tools */
      interrupt_tools?: string[];
      /**
       * Max Concurrency
       * @default 1
       */
      max_concurrency?: number;
      /**
       * Max Model Calls
       * @default 10
       */
      max_model_calls?: number;
      /**
       * Max Tokens
       * @default 32000
       */
      max_tokens?: number;
      /**
       * Max Tool Calls
       * @default 20
       */
      max_tool_calls?: number;
      /**
       * Timeout Seconds
       * @default 120
       */
      timeout_seconds?: number | null;
    };
    /**
     * GrafanaConnectionInfo
     * @description 已配置默认连接的公开详情，无凭据、请求头或租户信息。
     */
    GrafanaConnectionInfo: {
      /**
       * Authentication
       * @constant
       */
      authentication: "Bearer";
      /** Name */
      name: string;
      /** Timeout Seconds */
      timeout_seconds: number;
      /** Tools */
      tools: components["schemas"]["GrafanaToolInfo"][];
      /**
       * Transport
       * @constant
       */
      transport: "streamable_http";
      /** Url */
      url: string;
    };
    /**
     * GrafanaToolInfo
     * @description 本地授权目录的说明，不能代表远端实际可用性。
     */
    GrafanaToolInfo: {
      /** Category */
      category: string;
      /** Name */
      name: string;
      /** Summary */
      summary: string;
    };
    /**
     * GrantView
     * @description 策略名称只由服务端目录投影。
     */
    GrantView: {
      /** Allowed Output Paths */
      allowed_output_paths: string[];
      /** Can Execute */
      can_execute: boolean;
      /** Can Read */
      can_read: boolean;
      /** Policy Id */
      policy_id: string;
      /** Policy Name */
      policy_name: string;
    };
    /**
     * Health
     * @description 脱敏的当前租户可用状态。
     */
    Health: {
      /** Message */
      message: string;
      /**
       * Status
       * @enum {string}
       */
      status: "ready" | "unconfigured" | "unavailable";
    };
    /**
     * History
     * @description 会话内按时间顺序展示运行和协作。
     */
    History: {
      chat: components["schemas"]["ChatView"];
      /** Messages */
      messages: components["schemas"]["MessageView"][];
      /**
       * Messages Truncated
       * @default false
       */
      messages_truncated?: boolean;
      /** Turns */
      turns: components["schemas"]["TurnView"][];
      /**
       * Turns Truncated
       * @default false
       */
      turns_truncated?: boolean;
    };
    /**
     * HistoryReportDocument
     * @description 持久报告公开视图，不公开身份请求键或父会话内容。
     */
    HistoryReportDocument: {
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Parent Run Id */
      parent_run_id: string | null;
      /** Report Digest */
      report_digest: string;
      statistics: components["schemas"]["HistoryReportStatistics"];
    };
    /**
     * HistoryReportPage
     * @description 本人运行的有界产物目录；截断不代表其余产物不存在。
     */
    HistoryReportPage: {
      /** Items */
      items: components["schemas"]["HistoryReportReference"][];
      /**
       * Limit
       * @default 10
       * @constant
       */
      limit?: 10;
      /** Truncated */
      truncated: boolean;
    };
    /**
     * HistoryReportReference
     * @description 有界产物摘要；正文通过独立授权入口读取，不在计划列表复制。
     */
    HistoryReportReference: {
      /**
       * Comparison Mode
       * @enum {string}
       */
      comparison_mode: "CANDIDATE" | "ORIGINAL_RECHECK";
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Policy Id */
      policy_id: string;
      /** Report Digest */
      report_digest: string;
      /** Sample Count */
      sample_count: number;
    };
    /**
     * HistoryReportStatistics
     * @description 不可变报告正文，明确选择性、未知证据和固定版本。
     */
    HistoryReportStatistics: {
      baseline: components["schemas"]["ReportSide"];
      /** Baselines */
      baselines: components["schemas"]["ReportVersion"][];
      candidate: components["schemas"]["ReportVersion"] | null;
      /**
       * Comparison Mode
       * @enum {string}
       */
      comparison_mode: "CANDIDATE" | "ORIGINAL_RECHECK";
      /**
       * Conclusion
       * @default 行为差异与证据不足
       * @constant
       */
      conclusion?: "行为差异与证据不足";
      decision_change: components["schemas"]["ReportRate"] | null;
      /** Decision Path */
      decision_path: string[] | null;
      /** Decision Unknown */
      decision_unknown: number | null;
      /** Evidence */
      evidence: components["schemas"]["ReportEvidence"][];
      /**
       * Interval
       * @default [start,end)
       * @constant
       */
      interval?: "[start,end)";
      labels?: components["schemas"]["ReportLabels"];
      replay: components["schemas"]["ReportSide"];
      result_change: components["schemas"]["ReportRate"];
      /** Result Unknown */
      result_unknown: number;
      /** Sample Count */
      sample_count: number;
      /**
       * Schema Version
       * @default 1
       * @constant
       */
      schema_version?: 1;
      selection: components["schemas"]["HistorySelection"];
      /**
       * Selection Method
       * @default EXPLICIT_RUNS
       * @constant
       */
      selection_method?: "EXPLICIT_RUNS";
      /**
       * Time Field
       * @default created_at
       * @constant
       */
      time_field?: "created_at";
      /**
       * Timing Note
       * @default 回放复用快照，耗时差异不代表生产提速
       * @constant
       */
      timing_note?: "回放复用快照，耗时差异不代表生产提速";
    };
    /**
     * HistorySelection
     * @description 单策略、单种类、显式窗口；不接受租户、权限或可信身份字段。
     */
    HistorySelection: {
      /**
       * Kind
       * @default RULE
       * @enum {string}
       */
      kind?: "RULE" | "SIMULATION";
      /** Policy Id */
      policy_id: string;
      window: components["schemas"]["HistoryWindow"];
    };
    /**
     * HistoryWindow
     * @description 用户选择窗口上限31天；真实计划可更长，但每次查询仍必须分段。
     */
    HistoryWindow: {
      /**
       * End
       * Format: date-time
       */
      end: string;
      /**
       * Start
       * Format: date-time
       */
      start: string;
    };
    /**
     * Hit
     * @description 匹配度与片段只取真实返回值，路径查找没有分数。
     */
    Hit: {
      /**
       * Abstract
       * @default
       */
      abstract?: string;
      layer?: components["schemas"]["Layer"] | null;
      /**
       * Overview
       * @default
       */
      overview?: string;
      /** Score */
      score?: number | null;
      /**
       * Snippet
       * @default
       */
      snippet?: string;
      /** Uri */
      uri: string;
    };
    /** HTTPValidationError */
    HTTPValidationError: {
      /** Detail */
      detail?: components["schemas"]["ValidationError"][];
    };
    /**
     * HumanWaitInterval
     * @description 由同一attempt的pause/resume审计配对；展示已记录时间，不推断真实操作时刻。
     */
    HumanWaitInterval: {
      /** Attempt */
      attempt: number;
      /**
       * Finished At
       * Format: date-time
       */
      finished_at: string;
      /** Seconds */
      seconds: number;
      /**
       * Source
       * @default pause_resume_audit
       * @constant
       */
      source?: "pause_resume_audit";
      /**
       * Started At
       * Format: date-time
       */
      started_at: string;
    };
    /**
     * Imported
     * @description 只在语义处理与向量队列均确认后报告完成。
     */
    Imported: {
      /**
       * State
       * @enum {string}
       */
      state: "indexed" | "pending" | "failed";
      /** Uri */
      uri: string;
    };
    /**
     * InitialPosition
     * @description 仅首次初始化分区时使用，之后始终沿用持久位置。
     * @enum {string}
     */
    InitialPosition: "LATEST" | "EARLIEST";
    /**
     * IssueCredential
     * @description 签发长期凭据，只接收名称和单次操作标识，不接受到期或轮换参数。
     */
    IssueCredential: {
      /** Name */
      name: string;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
    };
    /**
     * ItemView
     * @description 待确认卡与进度。
     */
    ItemView: {
      /** Chat Uid */
      chat_uid: string;
      /** Choices */
      choices: string[];
      /** Context */
      context: string;
      /** Done Means */
      done_means: string;
      /** Events */
      events: string[];
      /**
       * Events Truncated
       * @default false
       */
      events_truncated?: boolean;
      /** Question */
      question: string;
      /** Revision */
      revision: number;
      state: components["schemas"]["State"];
      /** Title */
      title: string;
      /** Uid */
      uid: string;
    };
    JsonValue: unknown;
    /** KafkaConnectionInput */
    KafkaConnectionInput: {
      /** Bootstrap Servers */
      bootstrap_servers: string[];
      credential?: components["schemas"]["CredentialInput"] | null;
      /**
       * Sasl Mechanism
       * @default PLAIN
       * @enum {string}
       */
      sasl_mechanism?: "PLAIN" | "SCRAM-SHA-256" | "SCRAM-SHA-512";
      /**
       * Security Protocol
       * @default PLAINTEXT
       * @enum {string}
       */
      security_protocol?: "PLAINTEXT" | "SSL" | "SASL_PLAINTEXT" | "SASL_SSL";
    };
    /**
     * KafkaInputDiagnostic
     * @description 安全字段诊断；不保存验证器原始异常文本或消息值。
     */
    KafkaInputDiagnostic: {
      /** Code */
      code: string;
      /** Schema Path */
      schema_path?: string | null;
      /** Source Pointer */
      source_pointer?: string | null;
      /** Target Field */
      target_field?: string | null;
    };
    /**
     * KafkaInputEntry
     * @description 一个触发器对应一个发布映射；Schema 快照由应用服务核验来源。
     */
    KafkaInputEntry: {
      /** Cashier Withdraw V1 Site */
      cashier_withdraw_v1_site?: string | null;
      /** Data */
      data?: {
        [key: string]: string;
      };
      request: components["schemas"]["KafkaRequestMapping"];
      /** Source Revision */
      source_revision: number;
      /** Source Schema */
      source_schema: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Source Schema Digest */
      source_schema_digest: string;
      /** Trigger Id */
      trigger_id: string;
    };
    /**
     * KafkaInputEvidence
     * @description 当次接受尝试使用的版本事实；空字段表示尚未选定，不能推测。
     */
    KafkaInputEvidence: {
      /** Bundle Digest */
      bundle_digest?: string | null;
      /** Diagnostics */
      diagnostics?: components["schemas"]["KafkaInputDiagnostic"][];
      /** Mapping Digest */
      mapping_digest?: string | null;
      /** Policy Version */
      policy_version?: number | null;
      /**
       * Schema Version
       * @default 1
       * @constant
       */
      schema_version?: 1;
      /** Trigger Revision */
      trigger_revision: number;
      /** Trigger Schema Digest */
      trigger_schema_digest?: string | null;
    };
    /**
     * KafkaInputPreviewCommand
     * @description 预览未保存映射和人工样例，不接受可信场景/身份。
     */
    KafkaInputPreviewCommand: {
      /** Input Schema */
      input_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      mapping: components["schemas"]["KafkaInputEntry"];
      /** Sample */
      sample: {
        [key: string]: components["schemas"]["JsonValue"];
      };
    };
    /**
     * KafkaInputPreviewResponse
     * @description 预览只能声称未执行，输出为规范化请求或安全诊断。
     */
    KafkaInputPreviewResponse: {
      /** Diagnostics */
      diagnostics?: components["schemas"]["KafkaInputDiagnostic"][];
      /**
       * Execution Status
       * @default NOT_RUN
       * @constant
       */
      execution_status?: "NOT_RUN";
      /** Inputs */
      inputs?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Request */
      request?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Valid */
      valid: boolean;
    };
    /**
     * KafkaInputSourcePage
     * @description 候选修订和来源当前修订分别表达。
     */
    KafkaInputSourcePage: {
      /** Change Id */
      change_id: string;
      /** Items */
      items: components["schemas"]["KafkaInputSourceSummary"][];
      /** Revision */
      revision: number;
      /** Total */
      total: number;
    };
    /**
     * KafkaInputSourceResponse
     * @description 固定Schema快照及有限字段目录，供画布和Agent共用。
     */
    KafkaInputSourceResponse: {
      /** Change Id */
      change_id: string;
      /** Enabled */
      enabled: boolean;
      /** Fields */
      fields: components["schemas"]["KafkaSchemaField"][];
      /** Message Schema */
      message_schema: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /** Schema Digest */
      schema_digest: string | null;
      /** Source Revision */
      source_revision: number;
      /** Topic */
      topic: string;
      /** Trigger Id */
      trigger_id: string;
    };
    /**
     * KafkaInputSourceSummary
     * @description 来源元信息，不包含Schema正文或连接凭据。
     */
    KafkaInputSourceSummary: {
      /** Enabled */
      enabled: boolean;
      /** Has Schema */
      has_schema: boolean;
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /** Schema Digest */
      schema_digest: string | null;
      /** Topic */
      topic: string;
      /** Trigger Id */
      trigger_id: string;
    };
    /**
     * KafkaRequestMapping
     * @description 四个必填业务协议字段的显式来源，场景由可信触发器决定。
     */
    KafkaRequestMapping: {
      /** Business Id */
      business_id: string;
      /** Event Time */
      event_time: string;
      /** Request Id */
      request_id: string;
      /** Subject Id */
      subject_id: string;
    };
    /**
     * KafkaSchemaField
     * @description 供画布选择的有限字段目录；数组本身可选，具体下标须明确配置。
     */
    KafkaSchemaField: {
      /** Description */
      description?: string | null;
      /** Label */
      label: string;
      /** Pointer */
      pointer: string;
      /** Required */
      required: boolean;
      /** Types */
      types: string[];
    };
    /**
     * KafkaSubscriptionResponse
     * @description 共享订阅公开投影；位置只展示初始化分区数量。
     */
    KafkaSubscriptionResponse: {
      /** Connection Id */
      connection_id: string;
      /** Connection Name */
      connection_name: string;
      /** Connection Revision */
      connection_revision: number;
      /** Consumer Group */
      consumer_group: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Enabled Triggers */
      enabled_triggers: number;
      /** Id */
      id: string;
      initial_position: components["schemas"]["InitialPosition"];
      /** Initialized Partitions */
      initialized_partitions: number;
      /** Revision */
      revision: number;
      /** Source Id */
      source_id: string;
      /** Topic */
      topic: string;
    };
    /**
     * KafkaTriggerResponse
     * @description 友好的关联名称与固定配置；不包含独立身份的凭据。
     */
    KafkaTriggerResponse: {
      /** Connection Id */
      connection_id: string;
      /** Connection Name */
      connection_name: string;
      /** Connection Revision */
      connection_revision: number;
      /**
       * Consumed Messages
       * @default 0
       */
      consumed_messages?: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      initial_position: components["schemas"]["InitialPosition"];
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Name */
      name: string;
      /** Policy Id */
      policy_id: string;
      /** Policy Name */
      policy_name: string;
      /** Revision */
      revision: number;
      routing_rule?: components["schemas"]["MessageRoutingRule"] | null;
      /** @default UNKNOWN */
      runtime_status?: components["schemas"]["ConsumerRuntimeStatus"];
      /** Scenario */
      scenario: string;
      /** Service Identity Id */
      service_identity_id: string;
      /** Subscription Id */
      subscription_id: string;
      /** Topic */
      topic: string;
    };
    /**
     * KafkaTriggerRevisionResponse
     * @description 不可变公开配置历史，不根据当前名称重写旧正文。
     */
    KafkaTriggerRevisionResponse: {
      /** Content Digest */
      content_digest: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Definition */
      definition: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Revision */
      revision: number;
      /** Trigger Id */
      trigger_id: string;
    };
    /**
     * Kind
     * @description 答复只能由受信的完成处理器产生。
     * @enum {string}
     */
    Kind: "handoff" | "question" | "reply";
    /**
     * Layer
     * @description 摘要、概览与文件内容。
     * @enum {string}
     */
    Layer: "L0" | "L1" | "L2";
    /**
     * Listing
     * @description 目录顺序与下一页信息由上游确定。
     */
    Listing: {
      /** Has More */
      has_more: boolean;
      /** Items */
      items: components["schemas"]["Entry"][];
    };
    /**
     * ListResourceScope
     * @description 名单范围由固定 Profile 授予；空选不授权，tenant 仅指当前可信租户。
     */
    ListResourceScope: {
      /** List Ids */
      list_ids?: string[];
      /**
       * Mode
       * @default selected
       * @enum {string}
       */
      mode?: "selected" | "tenant";
    };
    /**
     * LoginCommand
     * @description 登录输入；tenant 用于同名账号隔离。
     */
    LoginCommand: {
      /** Password */
      password: string;
      /**
       * Tenant Id
       * @default default
       */
      tenant_id?: string;
      /** Username */
      username: string;
    };
    /**
     * LoginComplete
     * @description 签发成功响应；刷新秘密通过HttpOnly Cookie单独交付。
     */
    LoginComplete: {
      /** Access Token */
      access_token: string;
      /** Csrf Token */
      csrf_token?: string | null;
      /** Expires In */
      expires_in: number;
      /** Recovery Codes */
      recovery_codes?: string[] | null;
      /**
       * Session Expires At
       * Format: date-time
       */
      session_expires_at: string;
      /**
       * Token Type
       * @default bearer
       * @constant
       */
      token_type?: "bearer";
      user: components["schemas"]["SessionUser"];
    };
    /**
     * LoginPhase
     * @description 仅已验证的登录可由原会话一次性提交。
     * @enum {string}
     */
    LoginPhase: "starting" | "waiting" | "verifying" | "ready" | "failed";
    /**
     * LoginRequest
     * @description 创建和续登互斥。已有连接的名称、版本、模型只能从当前修订读取。
     */
    LoginRequest: {
      /** Connection Id */
      connection_id?: string | null;
      create?: components["schemas"]["CliTarget"] | null;
      /** Expected Revision */
      expected_revision?: number | null;
    };
    /**
     * LoginView
     * @description 无秘密的短期状态。URL 只允许完成设备码验证的固定页面。
     */
    LoginView: {
      /** Guidance */
      guidance: string;
      /** Login Id */
      login_id: string;
      phase: components["schemas"]["LoginPhase"];
      /** Remaining Seconds */
      remaining_seconds: number;
      /** User Code */
      user_code?: string | null;
      verification_url?: components["schemas"]["VerificationUrl"] | null;
    };
    /**
     * LogPage
     * @description 最新记录在前，空页也可能有后续检索窗口。
     */
    LogPage: {
      /** Before */
      before: number | null;
      /** Lines */
      lines: string[];
    };
    /**
     * ManualTriggerCommand
     * @description 手动补跑独立幂等标识；显式时间窗必须完整并带原因。
     */
    ManualTriggerCommand: {
      /** Idempotency Key */
      idempotency_key: string;
      /**
       * Reason
       * @default 手动执行
       */
      reason?: string;
      /** Window End */
      window_end?: string | null;
      /** Window Start */
      window_start?: string | null;
    };
    /**
     * MCPBinding
     * @description v4 固定连接上的进一步收权；空白名单不授予任何远端能力。
     */
    MCPBinding: {
      /** Allowed Tools */
      allowed_tools?: string[];
      /** Connection Id */
      connection_id: string;
      /**
       * Timeout Seconds
       * @default 30
       */
      timeout_seconds?: number;
    };
    /**
     * MCPConnectionCommand
     * @description 只允许管理员配置的显式远程连接及工具白名单。
     */
    MCPConnectionCommand: {
      /** Allowed Tools */
      allowed_tools?: string[];
      credential?: components["schemas"]["MCPCredential"] | null;
      /** Name */
      name: string;
      /**
       * Transport
       * @default streamable_http
       * @enum {string}
       */
      transport?: "streamable_http" | "sse";
      /** Url */
      url: string;
    };
    /**
     * MCPCredential
     * @description MCP Bearer 由服务端解析，禁止进入 Profile 或模型提示。
     */
    MCPCredential: {
      /** Bearer Token */
      bearer_token: string;
    };
    /**
     * MCPDiscoveryResult
     * @description 实时握手并完成目录发现后的结果。空工具交集不表示连接失败。
     */
    MCPDiscoveryResult: {
      /**
       * Checked At
       * Format: date-time
       */
      checked_at: string;
      /** Duration Ms */
      duration_ms: number;
      /**
       * Status
       * @default SUCCEEDED
       * @constant
       */
      status?: "SUCCEEDED";
      /** Tools */
      tools: components["schemas"]["DiscoveredMCPTool"][];
    };
    /**
     * MemoryInput
     * @description 对所有可写字段执行相同秘密检测，正文不进入拒绝日志。
     */
    MemoryInput: {
      /**
       * Active
       * @default true
       */
      active?: boolean;
      /** Content */
      content: string;
      /**
       * Revision
       * @default 0
       */
      revision?: number;
      /** @default 手动记录 */
      source?: components["schemas"]["Title"];
      /** Topic */
      topic: string;
    };
    /**
     * MemoryOptions
     * @description 保留期由平台清理而非Store隐式TTL；缺失预算保留历史默认，新建工厂另行指定。
     */
    MemoryOptions: {
      /**
       * Context Token Budget
       * @default 16000
       */
      context_token_budget?: number | null;
      /**
       * Cross Thread
       * @default false
       */
      cross_thread?: boolean;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /**
       * Retention Days
       * @default 30
       */
      retention_days?: number;
    };
    /**
     * MemoryView
     * @description 人工维护的记录时间。
     */
    MemoryView: {
      /**
       * Active
       * @default true
       */
      active?: boolean;
      /** Content */
      content: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /**
       * Revision
       * @default 0
       */
      revision?: number;
      /** @default 手动记录 */
      source?: components["schemas"]["Title"];
      /** Topic */
      topic: string;
      /** Uid */
      uid: string;
    };
    /**
     * MessageAttemptResponse
     * @description 提交阶段的历史错误，不包含异常正文或原始载荷。
     */
    MessageAttemptResponse: {
      /** Actor Id */
      actor_id: string;
      /** Attempt */
      attempt: number;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Id */
      id: string;
      input_evidence?: components["schemas"]["KafkaInputEvidence"] | null;
      /** Status */
      status: string;
    };
    /**
     * MessageCondition
     * @description 路径为 JSON Pointer，比较值保持 JSON 类型，不隐式将数字转换成字符串。
     */
    MessageCondition: {
      operator: components["schemas"]["RouteOperator"];
      /** Pointer */
      pointer: string;
      value?: components["schemas"]["JsonValue"];
    };
    /**
     * MessageHeaderResponse
     * @description 以有序数组表示 header，null 与空字节分开。
     */
    MessageHeaderResponse: {
      /** Key */
      key: string;
      /** Value Base64 */
      value_base64: string | null;
    };
    /**
     * MessageOperationCommand
     * @description 同一次人工确认重试必须复用幂等键；不接受身份字段。
     */
    MessageOperationCommand: {
      /** Idempotency Key */
      idempotency_key: string;
    };
    /**
     * MessageOperationResponse
     * @description 操作受理与运行最终状态分别展示。
     */
    MessageOperationResponse: {
      /** Action */
      action: string;
      /** Actor Id */
      actor_id: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Id */
      id: string;
      /** Message Id */
      message_id: string;
      /** Route Id */
      route_id?: string | null;
      /** Run Id */
      run_id: string | null;
      /** Source Run Id */
      source_run_id: string | null;
      /** Status */
      status: string;
      /** Version Mode */
      version_mode: string | null;
    };
    /** MessagePage[KafkaSubscriptionResponse] */
    MessagePage_KafkaSubscriptionResponse_: {
      /** Items */
      items: components["schemas"]["KafkaSubscriptionResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[KafkaTriggerResponse] */
    MessagePage_KafkaTriggerResponse_: {
      /** Items */
      items: components["schemas"]["KafkaTriggerResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[KafkaTriggerRevisionResponse] */
    MessagePage_KafkaTriggerRevisionResponse_: {
      /** Items */
      items: components["schemas"]["KafkaTriggerRevisionResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[MessageAttemptResponse] */
    MessagePage_MessageAttemptResponse_: {
      /** Items */
      items: components["schemas"]["MessageAttemptResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[MessageOperationResponse] */
    MessagePage_MessageOperationResponse_: {
      /** Items */
      items: components["schemas"]["MessageOperationResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[MessageResponse] */
    MessagePage_MessageResponse_: {
      /** Items */
      items: components["schemas"]["MessageResponse"][];
      /** Total */
      total: number;
    };
    /** MessagePage[MessageRouteResponse] */
    MessagePage_MessageRouteResponse_: {
      /** Items */
      items: components["schemas"]["MessageRouteResponse"][];
      /** Total */
      total: number;
    };
    /**
     * MessagePayloadResponse
     * @description 仅 data.read 可读取的完整字节投影；非法 UTF8 仍有 base64。
     */
    MessagePayloadResponse: {
      /** Headers */
      headers: components["schemas"]["MessageHeaderResponse"][];
      /** Key Base64 */
      key_base64: string | null;
      /** Message Id */
      message_id: string;
      /** Metadata Size */
      metadata_size: number | null;
      /** Payload Size */
      payload_size: number | null;
      /** Storage Status */
      storage_status: string;
      /** Value Base64 */
      value_base64: string | null;
      /** Value Text */
      value_text: string | null;
    };
    /**
     * MessageReplayCommand
     * @description 仅回放当前消息关联运行；可显式补充缺失的源业务编号，不改源证据。
     */
    MessageReplayCommand: {
      /** Business Id */
      business_id?: string | null;
      /** Candidate Change Id */
      candidate_change_id?: string | null;
      /** Idempotency Key */
      idempotency_key: string;
      /** Source Run Id */
      source_run_id?: string | null;
    };
    /**
     * MessageReprocessCommand
     * @description 默认使用原策略；业务编号继承源，源缺失才需显式提供，不改源记录。
     */
    MessageReprocessCommand: {
      /** Business Id */
      business_id?: string | null;
      /** Idempotency Key */
      idempotency_key: string;
      /** @default ORIGINAL */
      version_mode?: components["schemas"]["VersionMode"];
    };
    /**
     * MessageResponse
     * @description 列表不含大正文或凭据，历史未知长度不伪造为零。
     */
    MessageResponse: {
      /**
       * Accepted Routes
       * @default 0
       */
      accepted_routes?: number;
      /** Broker Timestamp */
      broker_timestamp: number | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Id */
      id: string;
      /** Metadata Size */
      metadata_size: number | null;
      /** Next Attempt At */
      next_attempt_at: string | null;
      /** Offset */
      offset: number;
      /** Partition */
      partition: number;
      /** Payload Digest */
      payload_digest: string;
      /** Payload Size */
      payload_size: number | null;
      /**
       * Pending Routes
       * @default 0
       */
      pending_routes?: number;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Name */
      policy_name?: string | null;
      /**
       * Rejected Routes
       * @default 0
       */
      rejected_routes?: number;
      /**
       * Route Count
       * @default 0
       */
      route_count?: number;
      /** @default LEGACY */
      routing_mode?: components["schemas"]["MessageRoutingMode"];
      /** Run Id */
      run_id: string | null;
      /** Scenario */
      scenario: string | null;
      /** Source Id */
      source_id: string;
      /** Status */
      status: string;
      /** Storage Status */
      storage_status: string;
      /** Submit Attempts */
      submit_attempts: number;
      /** Subscription Id */
      subscription_id?: string | null;
      /** Topic */
      topic: string;
      /** Updated At */
      updated_at: string | null;
    };
    /** MessageRoutePreviewResult */
    MessageRoutePreviewResult: {
      /** Matched */
      matched: boolean;
      /** Name */
      name: string;
      /** Policy Id */
      policy_id: string;
    };
    /**
     * MessageRouteResponse
     * @description 单策略处理事实；status 为运行接受状态，不代表 Run 终态。
     */
    MessageRouteResponse: {
      /** Actor Id */
      actor_id: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Error Code */
      error_code: string | null;
      /** Id */
      id: string;
      /** Message Id */
      message_id: string;
      /** Next Attempt At */
      next_attempt_at: string | null;
      /** Policy Id */
      policy_id: string;
      /** Policy Name */
      policy_name: string;
      /** Policy Version */
      policy_version?: number | null;
      /** Run Id */
      run_id: string | null;
      /** Run Status */
      run_status?: string | null;
      /** Scenario */
      scenario: string;
      /** Status */
      status: string;
      /** Submit Attempts */
      submit_attempts: number;
      /** Trigger Id */
      trigger_id: string;
      /** Trigger Name */
      trigger_name: string;
      /** Trigger Revision */
      trigger_revision: number;
      /**
       * Updated At
       * Format: date-time
       */
      updated_at: string;
    };
    /** MessageRoutesPreviewResponse */
    MessageRoutesPreviewResponse: {
      /** Diagnostic */
      diagnostic?: string | null;
      /** Routes */
      routes: components["schemas"]["MessageRoutePreviewResult"][];
      /** Schema Valid */
      schema_valid: boolean;
      /** Valid Json */
      valid_json: boolean;
    };
    /**
     * MessageRoutingMode
     * @description 历史单策略与受管理多策略的事实边界，不根据状态猜测。
     * @enum {string}
     */
    MessageRoutingMode: "LEGACY" | "TRIGGER";
    /**
     * MessageRoutingRule
     * @description 未配置条件表示匹配全部；条件组最多16项，禁止空组造成静默全匹配。
     */
    MessageRoutingRule: {
      /** Conditions */
      conditions: components["schemas"]["MessageCondition"][];
      /**
       * Mode
       * @default ALL
       * @enum {string}
       */
      mode?: "ALL" | "ANY";
    };
    /**
     * MessageStatistics
     * @description 按当前筛选统计持久积压和已保存原文体积，不读取原文本身。
     */
    MessageStatistics: {
      /** Oldest Pending At */
      oldest_pending_at: string | null;
      /** Pending Messages */
      pending_messages: number;
      /**
       * Pending Routes
       * @default 0
       */
      pending_routes?: number;
      /** Rejected Messages */
      rejected_messages: number;
      /**
       * Rejected Routes
       * @default 0
       */
      rejected_routes?: number;
      /** Stored Bytes */
      stored_bytes: number;
      /** Total Messages */
      total_messages: number;
      /**
       * Total Routes
       * @default 0
       */
      total_routes?: number;
      /** Unavailable Payloads */
      unavailable_payloads: number;
    };
    /**
     * MessageView
     * @description 有向消息与同链回报。
     */
    MessageView: {
      /** Content */
      content: string;
      /** Correlation Id */
      correlation_id: string;
      /** Hop Depth */
      hop_depth: number;
      kind: components["schemas"]["Kind"];
      /** Pending */
      pending: boolean;
      /** Source */
      source: string;
      /** Target */
      target: string;
      /** Uid */
      uid: string;
    };
    /**
     * MeView
     * @description 当前固定账号类型、能力和本人安全摘要。
     */
    MeView: {
      /** Id */
      id: string;
      /**
       * Is Admin
       * @default false
       */
      is_admin?: boolean;
      /**
       * Kind
       * @default human
       */
      kind?: string;
      /**
       * Mfa Enabled
       * @default false
       */
      mfa_enabled?: boolean;
      /**
       * Mfa Required
       * @default true
       */
      mfa_required?: boolean;
      /** Permissions */
      permissions: string[];
      /**
       * Roles
       * @default []
       */
      roles?: components["schemas"]["ActorRoleSummary"][];
      /** Session Expires At */
      session_expires_at?: string | null;
      /** Tenant Id */
      tenant_id: string;
      /** Username */
      username: string;
    };
    /**
     * MfaRequired
     * @description 密码成功仅产生限定MFA挑战，不能用于业务访问。
     */
    MfaRequired: {
      /** Challenge Token */
      challenge_token: string;
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
      /**
       * Next Step
       * @default mfa
       * @constant
       */
      next_step?: "mfa";
    };
    /**
     * ModelCapabilityDeclaration
     * @description 新建及显式能力更新只承认明确支持的项，未知能力不默认授予。
     */
    ModelCapabilityDeclaration: {
      /**
       * Context Window
       * @description 已声明模型上下文窗口；未知时不猜测，超窗后触发压缩
       */
      context_window?: number | null;
      /**
       * Streaming
       * @default false
       */
      streaming?: boolean;
      /**
       * Structured Output
       * @default false
       */
      structured_output?: boolean;
      /**
       * Temperature
       * @default false
       */
      temperature?: boolean;
      /**
       * Top P
       * @default false
       */
      top_p?: boolean;
    };
    /**
     * ModelConnectionCommand
     * @description 登记模型端点、请求协议、能力及加密凭据。
     */
    ModelConnectionCommand: {
      /** Base Url */
      base_url: string;
      capabilities?: components["schemas"]["ModelCapabilityDeclaration"];
      credential: components["schemas"]["ModelCredential"];
      /** Model Capabilities */
      model_capabilities?: {
        [key: string]: components["schemas"]["ModelCapabilityDeclaration"];
      };
      /** Model Ids */
      model_ids: string[];
      /** Name */
      name: string;
      /** Preset Id */
      preset_id?: string | null;
      /**
       * Provider
       * @default openai
       * @enum {string}
       */
      provider?: "openai" | "openai-compatible" | "anthropic";
    };
    /**
     * ModelCredential
     * @description 明文密钥仅存在入参和服务端解密结果，不返回管理页面。
     */
    ModelCredential: {
      /** Api Key */
      api_key: string;
    };
    /**
     * ModelProbeCommand
     * @description 用已登记的一个模型执行一次有界测试。
     */
    ModelProbeCommand: {
      /** Model Id */
      model_id: string;
    };
    /**
     * ModelProviderList
     * @description 完整厂商目录，一次读取即可在管理页面选择模板。
     */
    ModelProviderList: {
      /** Items */
      items: components["schemas"]["ModelProviderPreset"][];
    };
    /**
     * ModelProviderPreset
     * @description 用于建立连接的公开模板。数量仅统计本租户有效登记，包括已停用连接。
     */
    ModelProviderPreset: {
      /**
       * Auth Hint
       * @default 使用该平台签发的 API Key，通过 Authorization: Bearer 认证。
       */
      auth_hint: string;
      /** Base Url */
      base_url: string | null;
      /**
       * Connection Count
       * @default 0
       */
      connection_count: number;
      /** Console Url */
      console_url: string | null;
      /** Docs Url */
      docs_url: string | null;
      /** Id */
      id: string;
      /** Model Hint */
      model_hint: string;
      /** Name */
      name: string;
      /**
       * Provider
       * @enum {string}
       */
      provider: "openai" | "openai-compatible" | "anthropic";
      /** Region Hint */
      region_hint: string | null;
    };
    /**
     * ModelRequestOutcome
     * @description RESERVED不证明已发送；最终观察状态也不等于供应商计费结论。
     * @enum {string}
     */
    ModelRequestOutcome:
      | "RESERVED"
      | "SUCCEEDED"
      | "FAILED"
      | "CANCELLED"
      | "TIMED_OUT"
      | "UNKNOWN";
    /**
     * ModelRequestUsageView
     * @description 一个预留槽的观测；started_at仅证明预留，不证明请求到达供应商。
     */
    ModelRequestUsageView: {
      /** Call Index */
      call_index: number;
      /** Finished At */
      finished_at: string | null;
      outcome: components["schemas"]["ModelRequestOutcome"];
      /** Reported Input Tokens */
      reported_input_tokens: number | null;
      /** Reported Output Tokens */
      reported_output_tokens: number | null;
      /** Reported Total Tokens */
      reported_total_tokens: number | null;
      /** Reserved Tokens */
      reserved_tokens: number;
      /** Settled */
      settled: boolean;
      /**
       * Started At
       * Format: date-time
       */
      started_at: string;
    };
    /**
     * ModelRetryOptions
     * @description 只重试尚未释放输出的单次模型请求；次数不含首次调用。
     */
    ModelRetryOptions: {
      /**
       * Backoff Seconds
       * @default 0.5
       */
      backoff_seconds?: number;
      /**
       * Max Retries
       * @default 0
       */
      max_retries?: number;
    };
    /**
     * Named
     * @description 可见伙伴或应用标识。
     */
    Named: {
      /** Name */
      name: string;
      /** Uid */
      uid: string;
    };
    /**
     * NoWindow
     * @description 无统计窗口不代表无限历史。
     */
    NoWindow: {
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "none";
    };
    /** PageResponse[ChangeResponse] */
    PageResponse_ChangeResponse_: {
      /** Items */
      items: components["schemas"]["ChangeResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[DeliveryAttemptResponse] */
    PageResponse_DeliveryAttemptResponse_: {
      /** Items */
      items: components["schemas"]["DeliveryAttemptResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[DeliverySummary] */
    PageResponse_DeliverySummary_: {
      /** Items */
      items: components["schemas"]["DeliverySummary"][];
      /** Total */
      total: number;
    };
    /** PageResponse[DestinationResponse] */
    PageResponse_DestinationResponse_: {
      /** Items */
      items: components["schemas"]["DestinationResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[PolicyResponse] */
    PageResponse_PolicyResponse_: {
      /** Items */
      items: components["schemas"]["PolicyResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[RunAttemptResponse] */
    PageResponse_RunAttemptResponse_: {
      /** Items */
      items: components["schemas"]["RunAttemptResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[RunListItemResponse] */
    PageResponse_RunListItemResponse_: {
      /** Items */
      items: components["schemas"]["RunListItemResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[RunResponse] */
    PageResponse_RunResponse_: {
      /** Items */
      items: components["schemas"]["RunResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[VersionResponse] */
    PageResponse_VersionResponse_: {
      /** Items */
      items: components["schemas"]["VersionResponse"][];
      /** Total */
      total: number;
    };
    /** PageResponse[WorkflowOperation] */
    PageResponse_WorkflowOperation_: {
      /** Items */
      items: components["schemas"]["WorkflowOperation"][];
      /** Total */
      total: number;
    };
    /**
     * PendingAgentApproval
     * @description 用户一次决定覆盖的全部动作，同一运行后续中断使用新的 attempt。
     */
    PendingAgentApproval: {
      /** Actions */
      actions: components["schemas"]["AgentApprovalAction"][];
      /** Attempt */
      attempt: number;
    };
    /**
     * Permission
     * @description 基础权限独立授权，审核不能由普通编辑权限推导。
     * @enum {string}
     */
    Permission:
      | "read"
      | "edit"
      | "review"
      | "publish"
      | "execute"
      | "data.read"
      | "connections.manage"
      | "identity.manage"
      | "accounts.read"
      | "accounts.manage"
      | "roles.read"
      | "roles.manage"
      | "applications.read"
      | "applications.manage"
      | "security.read"
      | "security.manage"
      | "security.audit.read";
    /**
     * Phase
     * @description 执行器持久化的唯一更新状态集合。
     * @enum {string}
     */
    Phase:
      | "idle"
      | "checking"
      | "pulling"
      | "restarting"
      | "verifying"
      | "succeeded"
      | "rolled_back"
      | "failed";
    /**
     * PolicyResponse
     * @description 策略目录与当前发布指针。
     */
    PolicyResponse: {
      /** Active Version */
      active_version: number | null;
      business_domain?: components["schemas"]["WorkflowBusinessDomain"] | null;
      check_requirements?: components["schemas"]["CheckRequirements"] | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Deleted At */
      deleted_at?: string | null;
      /** Description */
      description: string;
      /** Id */
      id: string;
      /**
       * Lifecycle Revision
       * @default 1
       */
      lifecycle_revision?: number;
      /** Name */
      name: string;
      /**
       * Paused
       * @default false
       */
      paused?: boolean;
      /**
       * Rollout Active
       * @default false
       */
      rollout_active?: boolean;
      /** Scenario */
      scenario: string;
      /** @default UNPUBLISHED */
      status?: components["schemas"]["WorkflowStatus"];
    };
    /**
     * PolicyToolCatalog
     * @description 有界工具目录；禁止一次加载无限扩展的工具 Schema。
     */
    PolicyToolCatalog: {
      /** Default Mcp */
      default_mcp?: string | null;
      /** Items */
      items: components["schemas"]["PolicyToolOption"][];
      /** Limit */
      limit: number;
      /** Offset */
      offset: number;
      /** Total */
      total: number;
    };
    /**
     * PolicyToolOption
     * @description 目录只描述资格与输入，不替代每次执行授权。
     */
    PolicyToolOption: {
      /** Available */
      available: boolean;
      /** Description */
      description: string;
      /** Input Schema */
      input_schema: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Name */
      name: string;
      /** Permissions */
      permissions: string[];
      /** Side Effect */
      side_effect: boolean;
      /** Unavailable Reason */
      unavailable_reason: string | null;
    };
    /**
     * Preview
     * @description source_uri 标明文件 L1 来自父目录。
     */
    Preview: {
      layer: components["schemas"]["Layer"];
      /** Source Uri */
      source_uri: string;
      /**
       * State
       * @enum {string}
       */
      state: "available" | "missing" | "directory";
      /**
       * Text
       * @default
       */
      text?: string;
      /** Uri */
      uri: string;
    };
    /** PreviewMessageRoute */
    PreviewMessageRoute: {
      /** Name */
      name: string;
      /** Policy Id */
      policy_id: string;
      routing_rule?: components["schemas"]["MessageRoutingRule"] | null;
    };
    /**
     * PreviewMessageRoutesCommand
     * @description 只预览用户提交的样例，不访问历史消息，不调用 Workflow。
     */
    PreviewMessageRoutesCommand: {
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Routes */
      routes: components["schemas"]["PreviewMessageRoute"][];
      /** Sample */
      sample: string;
    };
    /**
     * ProfileView
     * @description 工作台角色和待办总数。
     */
    ProfileView: {
      /** Agent Revision */
      agent_revision: number;
      /**
       * Agent Uid
       * Format: uuid
       */
      agent_uid: string;
      /** Applications */
      applications?: string[];
      /**
       * Avatar
       * @default 协
       */
      avatar?: string;
      /**
       * Color
       * @default primary
       * @enum {string}
       */
      color?: "primary" | "success" | "info" | "warning";
      description: components["schemas"]["Body"];
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /**
       * External
       * @default false
       */
      external?: boolean;
      /** Name */
      name: string;
      /** Needs */
      needs: number;
      /** Partners */
      partners?: string[];
      /**
       * Restricted
       * @default false
       */
      restricted?: boolean;
      /**
       * Revision
       * @default 0
       */
      revision?: number;
      soul_prompt: components["schemas"]["Body"];
      /** Uid */
      uid: string;
    };
    /**
     * Progress
     * @description 每次受理更换代号。执行器不可达时 API 返回空进度，避免误报空闲。
     */
    Progress: {
      /**
       * Events
       * @default []
       */
      events?: string[];
      /**
       * Generation
       * Format: uuid
       */
      generation: string;
      /**
       * Manual Recovery
       * @default false
       */
      manual_recovery?: boolean;
      phase: components["schemas"]["Phase"];
      /** Target */
      target?: string | null;
    };
    /**
     * PromptExample
     * @description 配置示例只进入请求临时前缀，不构成会话消息或工具回执。
     */
    PromptExample: {
      /** Input */
      input:
        | string
        | {
            [key: string]: components["schemas"]["JsonValue"];
          };
      /** Output */
      output:
        | string
        | {
            [key: string]: components["schemas"]["JsonValue"];
          };
    };
    /**
     * PromptPreviewCommand
     * @description 纯预览草稿；revision 防止在过时编辑上下文中误认结果。
     */
    PromptPreviewCommand: {
      config: components["schemas"]["AgentConfig"];
      /** Expected Revision */
      expected_revision: number;
      policy_context?: components["schemas"]["AgentPolicyContext"] | null;
      sample: components["schemas"]["PromptPreviewInput"];
      /** Thread Id */
      thread_id?: string | null;
    };
    /**
     * PromptPreviewInput
     * @description 预览样例与发送共用用户数据形状，不含可信身份。
     */
    PromptPreviewInput: {
      /**
       * Content
       * @default
       */
      content?: string;
      /** Structured Input */
      structured_input?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
    };
    /**
     * PublicationResponse
     * @description MySQL权威发布结果；不再输出已退役的Git导出状态。
     */
    PublicationResponse: {
      /** Change Id */
      change_id: string | null;
      /** Content Digest */
      content_digest: string;
      /** Id */
      id: string;
      /** Policy Id */
      policy_id: string;
      /** Previous Version */
      previous_version: number | null;
      /** @default mysql */
      storage?: components["schemas"]["ConfigurationStorage"];
      /** Version */
      version: number;
    };
    /** PublicModelDirectory */
    PublicModelDirectory: {
      /** Items */
      items: components["schemas"]["PublicModelOption"][];
      /** Total */
      total: number;
    };
    /** PublicModelOption */
    PublicModelOption: {
      /** Id */
      id: string;
      /** Name */
      name: string;
    };
    /**
     * PublishCommand
     * @description 重试使用相同 key，跨操作复用返回冲突。
     */
    PublishCommand: {
      /** Idempotency Key */
      idempotency_key: string;
    };
    /**
     * PurgeThreadCommand
     * @description 确认仅清理会话内容，不会抹除 run 输入/结果、工具回执和审核审计。
     */
    PurgeThreadCommand: {
      /**
       * Confirmed
       * @constant
       */
      confirmed: true;
      /** Reason */
      reason: string;
    };
    /**
     * QualityPolicy
     * @description 缺失/陈旧策略由版本固定；水位字段表示来源已完整摄入的时刻。
     */
    QualityPolicy: {
      /** Max Age Seconds */
      max_age_seconds?: number | null;
      /**
       * Require Watermark
       * @default false
       */
      require_watermark?: boolean;
      /**
       * Required
       * @default true
       */
      required?: boolean;
      /** Watermark Path */
      watermark_path?: string | null;
    };
    /**
     * Question
     * @description 关键决策所需上下文与可选短答案。
     */
    Question: {
      /** Choices */
      choices?: components["schemas"]["Title"][];
      context: components["schemas"]["Body"];
      question: components["schemas"]["Title"];
    };
    /**
     * QueueDepth
     * @description 待领取消息数；null 表示本次无法获得该队列全部优先级桶的长度。
     */
    QueueDepth: {
      name: components["schemas"]["TaskQueue"];
      /** Pending */
      pending: number | null;
    };
    /**
     * ReadLayer
     * @description 按需读取一层，目录不提供全文。
     */
    ReadLayer: {
      layer: components["schemas"]["Layer"];
      /** Path */
      path: string;
    };
    /**
     * ReauthenticateCommand
     * @description 按本人当前启用方式重新认证。
     */
    ReauthenticateCommand: {
      /** Code */
      code?: string | null;
      /** Password */
      password: string;
      /** Recovery Code */
      recovery_code?: string | null;
    };
    /**
     * Reauthenticated
     * @description 近期验证时间由服务端记录，客户端不可自行提升。
     */
    Reauthenticated: {
      /** Auth Methods */
      auth_methods: string[];
      /**
       * Authenticated At
       * Format: date-time
       */
      authenticated_at: string;
    };
    /**
     * RecoverMfaCommand
     * @description 目标以当前密码消费管理员受限恢复凭据，不直接取得业务会话。
     */
    RecoverMfaCommand: {
      /** Password */
      password: string;
      /** Token */
      token: string;
    };
    /**
     * Register
     * @description 令牌只在登记时提交，以后只可停用并重新登记。
     */
    Register: {
      /**
       * Token
       * Format: password
       */
      token: string;
      /** Url */
      url: string;
    };
    /**
     * RejectCommand
     * @description 人工拒绝必须说明原因，拒绝后新 revision 重新检查。
     */
    RejectCommand: {
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * Release
     * @description 签名覆盖所有字段。日期使用 ISO 8601 日历日期。
     */
    Release: {
      /** Changelog */
      changelog: string;
      /**
       * Database Backward Compatible
       * @constant
       */
      database_backward_compatible: true;
      /** Expires At */
      expires_at: string;
      /** Image */
      image: string;
      /** Minimum Version */
      minimum_version: string;
      /** Published */
      published: string;
      /**
       * Schema Version
       * @constant
       */
      schema_version: 1;
      /** Security Required */
      security_required: boolean;
      /** Version */
      version: string;
    };
    /**
     * RemoveResource
     * @description 只能删除指定资源，整库删除需额外的修订检查。
     */
    RemoveResource: {
      /** Path */
      path: string;
    };
    /**
     * ReplayCommand
     * @description 空候选复核原版；业务编号继承源，源缺失须显式提供且不改源输入。
     *
     *     已知源编号与显式值不同返回 BUSINESS_ID_MISMATCH；修改候选后重复幂等键冲突。
     */
    ReplayCommand: {
      /** Business Id */
      business_id?: string | null;
      /** Candidate Change Id */
      candidate_change_id?: string | null;
      /** Expected Candidate Digest */
      expected_candidate_digest?: string | null;
      /** Expected Candidate Revision */
      expected_candidate_revision?: number | null;
      /** Idempotency Key */
      idempotency_key: string;
      /** Source Run Id */
      source_run_id: string;
    };
    /**
     * ReportEvidence
     * @description 不携带原始数据的固定引用，单样本耗时覆盖仍可追查。
     */
    ReportEvidence: {
      baseline: components["schemas"]["ReportVersion"];
      /** Decision Changed */
      decision_changed: boolean | null;
      /** Excluded Reason */
      excluded_reason: string | null;
      /** Replay Elapsed Ms */
      replay_elapsed_ms: number | null;
      /** Replay Run Id */
      replay_run_id: string;
      /** Replay Snapshot Keys */
      replay_snapshot_keys: string[];
      replay_status: components["schemas"]["RunStatus"];
      replay_version: components["schemas"]["ReportVersion"];
      /** Result Changed */
      result_changed: boolean | null;
      /** Snapshot Keys Truncated */
      snapshot_keys_truncated: boolean;
      /** Source Elapsed Ms */
      source_elapsed_ms: number | null;
      /** Source Run Id */
      source_run_id: string;
      /** Source Snapshot Keys */
      source_snapshot_keys: string[];
      source_status: components["schemas"]["RunStatus"];
    };
    /**
     * ReportLabels
     * @description 平台没有真实标签契约，任何计算分支都不能写入准确率或收益。
     */
    ReportLabels: {
      /** Accuracy */
      accuracy?: null;
      /** Benefit */
      benefit?: null;
      /**
       * Status
       * @default NOT_AVAILABLE
       * @constant
       */
      status?: "NOT_AVAILABLE";
    };
    /**
     * ReportQualitySummary
     * @description 状态率分母为固定节点/字段数；未知图与旧字段声明另行计数。
     */
    ReportQualitySummary: {
      /** Field Contract Unknown Nodes */
      field_contract_unknown_nodes: number;
      /** Fields */
      fields: {
        [key: string]: components["schemas"]["ReportRate"];
      };
      /** Graph Unknown Runs */
      graph_unknown_runs: number;
      /** Nodes */
      nodes: {
        [key: string]: components["schemas"]["ReportRate"];
      };
      /** Truncated Trace Runs */
      truncated_trace_runs: number;
    };
    /**
     * ReportRate
     * @description 分母为零时 ratio=null；比率最多12位小数，分子分母保持整数原值。
     */
    ReportRate: {
      /** Denominator */
      denominator: number;
      /** Numerator */
      numerator: number;
      /** Ratio */
      ratio: number | null;
    };
    /**
     * ReportSide
     * @description 一侧所有样本的状态、失败率、质量和按状态分开的耗时。
     */
    ReportSide: {
      failure_rate: components["schemas"]["ReportRate"];
      quality: components["schemas"]["ReportQualitySummary"];
      /** Statuses */
      statuses: {
        [key: string]: number;
      };
      /** Timing */
      timing: components["schemas"]["ReportTiming"][];
    };
    /**
     * ReportTiming
     * @description 某状态端到端毫秒：总量3位小数、均值6位小数，不是节点求和。
     */
    ReportTiming: {
      /** Available */
      available: number;
      /** Mean Ms */
      mean_ms: number | null;
      /** Samples */
      samples: number;
      status: components["schemas"]["RunStatus"];
      /** Total Ms */
      total_ms: number | null;
    };
    /**
     * ReportVersion
     * @description 源运行的固定版本，未发布模拟可以只有候选身份。
     */
    ReportVersion: {
      /** Bundle Digest */
      bundle_digest: string;
      /** Candidate Change Id */
      candidate_change_id?: string | null;
      /** Candidate Revision */
      candidate_revision?: number | null;
      /** Policy Version */
      policy_version?: number | null;
    };
    /**
     * RequestModelSelection
     * @description null取消单请求时限；缺字段保留历史30秒，SDK自身重试始终关闭。
     */
    RequestModelSelection: {
      /**
       * Connection Id
       * @default
       */
      connection_id?: string;
      /**
       * Max Tokens
       * @default 4096
       */
      max_tokens?: number;
      /**
       * Model Id
       * @default
       */
      model_id?: string;
      /**
       * Request Timeout Seconds
       * @default 30
       */
      request_timeout_seconds?: number | null;
      retry?: components["schemas"]["ModelRetryOptions"];
      /**
       * Streaming
       * @default true
       */
      streaming?: boolean;
      /** Temperature */
      temperature?: number | null;
      /** Top P */
      top_p?: number | null;
    };
    /**
     * ResetAccountPassword
     * @description 密码恢复只签发一次受限凭证，不返回目标JWT。
     */
    ResetAccountPassword: {
      /** Expected Revision */
      expected_revision: number;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      /** Reason */
      reason: string;
    };
    /**
     * ResourcePermissions
     * @description 维护默认仅所选策略；tenant维护不扩大policy_ids授权的历史读取。
     */
    ResourcePermissions: {
      /** Connection Ids */
      connection_ids?: string[];
      list_scope?: components["schemas"]["ListResourceScope"];
      /** Policy Ids */
      policy_ids?: string[];
      /**
       * Policy Scope
       * @default selected
       * @enum {string}
       */
      policy_scope?: "selected" | "tenant";
      skill_scope?: components["schemas"]["SkillResourceScope"];
    };
    /**
     * RestorePolicyCommand
     * @description 恢复软删策略时携带所见生效版本，避免旧页面覆盖后续发布事实。
     */
    RestorePolicyCommand: {
      /** Expected Active Version */
      expected_active_version: number | null;
      /** Reason */
      reason: string;
    };
    /**
     * ResultSource
     * @description 可消费结果来源与执行成功状态分离；空对象仍然是有效结果。
     * @enum {string}
     */
    ResultSource: "EXECUTION" | "FALLBACK" | "NONE";
    /**
     * ResumeAgentCommand
     * @description 恢复人工中断。卡片传入所见的 attempt 防止批准后续批次，旧客户端可省略。
     */
    ResumeAgentCommand: {
      /**
       * Decision
       * @enum {string}
       */
      decision: "approve" | "reject";
      /** Expected Attempt */
      expected_attempt?: number | null;
      /** Review Id */
      review_id?: string | null;
    };
    /**
     * RetryDeliveryCommand
     * @description 补投命令不允许修改目标、载荷或绝对过期时间。
     */
    RetryDeliveryCommand: {
      /** Idempotency Key */
      idempotency_key: string;
      /** Reason */
      reason: string;
    };
    /**
     * ReviewHistoryItem
     * @description 审核内容摘要和真实人工身份；不携带源数据或完整检查报告。
     */
    ReviewHistoryItem: {
      /** Base Version */
      base_version: number | null;
      /** Content Digest */
      content_digest: string;
      /** Decision */
      decision: string;
      /** Id */
      id: string;
      /** Matches Current Content */
      matches_current_content: boolean;
      /** Reason */
      reason: string | null;
      /** Report Digest */
      report_digest: string | null;
      /**
       * Reviewed At
       * Format: date-time
       */
      reviewed_at: string;
      /** Reviewer Id */
      reviewer_id: string;
      /** Revision */
      revision: number;
    };
    /**
     * ReviewHistoryResponse
     * @description 当前内容匹配仅表示版本绑定相同，不承诺仍满足发布门禁。
     */
    ReviewHistoryResponse: {
      /** Change Id */
      change_id: string;
      /** Current Revision */
      current_revision: number;
      /** Current Status */
      current_status: string;
      /** Items */
      items: components["schemas"]["ReviewHistoryItem"][];
      /** Origin */
      origin: string;
      /** Policy Id */
      policy_id: string;
      /** Total */
      total: number;
    };
    /**
     * ReviseConnectionCommand
     * @description 修改非秘密配置必须创建新 revision，不改变历史快照。
     */
    ReviseConnectionCommand: {
      /** Compatible Revisions */
      compatible_revisions?: number[] | null;
      config: components["schemas"]["ConnectionConfig"];
      credential?: components["schemas"]["CredentialInput"] | null;
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * RoleObservation
     * @description 本代副本的角色观察；旧心跳缺少工作负载，过期心跳保留上次回执距今秒数。
     */
    RoleObservation: {
      beat?: components["schemas"]["BeatActivity"] | null;
      /** Heartbeat Age Seconds */
      heartbeat_age_seconds?: number | null;
      phase: components["schemas"]["RolePhase"];
      worker?: components["schemas"]["WorkerLoad"] | null;
    };
    /**
     * RolePhase
     * @description active 表示工作中，standby 表示正常候选，unavailable 表示外部依赖暂时失联。
     * @enum {string}
     */
    RolePhase:
      | "starting"
      | "active"
      | "standby"
      | "unavailable"
      | "stopped"
      | "missing"
      | "stale";
    /**
     * RoleSummary
     * @description 账号详情中可公开的角色来源。
     */
    RoleSummary: {
      /** Code */
      code: string;
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /** Name */
      name: string;
    };
    /**
     * RollbackAgentCommand
     * @description 回退只移动已发布版本指针，不覆盖历史内容。
     */
    RollbackAgentCommand: {
      /** Revision */
      revision: number;
    };
    /**
     * RollbackCommand
     * @description 只回到已审核版本；必须提供当前版本及原因。
     */
    RollbackCommand: {
      /** Expected Version */
      expected_version: number;
      /** Idempotency Key */
      idempotency_key: string;
      /** Reason */
      reason: string;
      /** Target Version */
      target_version: number;
    };
    /**
     * RollingWindow
     * @description UTC 半开窗口 [as_of-offset-duration, as_of-offset)。
     */
    RollingWindow: {
      /** Duration Seconds */
      duration_seconds: number;
      /**
       * End Offset Seconds
       * @default 0
       */
      end_offset_seconds?: number;
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "rolling";
    };
    /**
     * RolloutAction
     * @description 发布事实中的灰度操作。
     * @enum {string}
     */
    RolloutAction: "start" | "adjust" | "stop" | "promote";
    /**
     * RolloutDecision
     * @description 首次受理写入的灰度证据；历史查询直接读取该快照。
     */
    RolloutDecision: {
      /** Basis Points */
      basis_points: number;
      /** Bucket */
      bucket: number;
      /** Candidate Version */
      candidate_version: number;
      /** Revision Id */
      revision_id: string;
      /** Stable Version */
      stable_version: number;
    };
    /**
     * RolloutOverview
     * @description 最近一轮灰度的权威状态与两个版本在该轮累计受理的运行。
     */
    RolloutOverview: {
      action: components["schemas"]["RolloutAction"];
      /** Basis Points */
      basis_points: number;
      candidate: components["schemas"]["TrafficCounts"];
      /** Candidate Version */
      candidate_version: number;
      /** Revision Id */
      revision_id: string;
      stable: components["schemas"]["TrafficCounts"];
      /** Stable Version */
      stable_version: number;
    };
    /**
     * RotateCredentialCommand
     * @description 轮换秘密代次，不改变策略所固定的非秘密连接 revision。
     */
    RotateCredentialCommand: {
      /** Compatible Revisions */
      compatible_revisions?: number[] | null;
      credential: components["schemas"]["CredentialInput"];
      /** Expected Generation */
      expected_generation: number;
    };
    /**
     * RouteOperator
     * @enum {string}
     */
    RouteOperator:
      | "EQ"
      | "NE"
      | "GT"
      | "GTE"
      | "LT"
      | "LTE"
      | "IN"
      | "CONTAINS"
      | "EXISTS";
    /**
     * RowcountSemantics
     * @description MySQL 驱动启用 FOUND_ROWS，UPDATE 返回匹配行数；未知数值保持空。
     * @enum {string}
     */
    RowcountSemantics: "matched" | "driver_reported" | "unknown";
    /** RuleSetPreviewCommand */
    RuleSetPreviewCommand: {
      /** Input Schema */
      input_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Inputs */
      inputs: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Output Schema */
      output_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Rule Ref */
      rule_ref: string;
      /** Rules */
      rules: {
        [key: string]: {
          [key: string]: components["schemas"]["JsonValue"];
        };
      };
      /** When */
      when?: string | null;
    };
    /** RuleSetPreviewResponse */
    RuleSetPreviewResponse: {
      /** Result */
      result?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Skipped
       * @default false
       */
      skipped?: boolean;
    };
    /**
     * RunAttemptResponse
     * @description 领取证据不输出执行 token；environment 为 null 表示历史环境未知。
     */
    RunAttemptResponse: {
      /** Attempt */
      attempt: number;
      /** Ended At */
      ended_at: string | null;
      environment: components["schemas"]["RuntimeEnvironment"] | null;
      /** Failure Evidence */
      failure_evidence: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Started At
       * Format: date-time
       */
      started_at: string;
      /** Status */
      status: string;
    };
    /**
     * RunGraphResponse
     * @description 固定运行图及版本定位；非策略运行 graph 为 null，不暴露 Agent 配置快照。
     */
    RunGraphResponse: {
      /** Bundle Digest */
      bundle_digest: string;
      /** Candidate Change Id */
      candidate_change_id: string | null;
      /** Candidate Revision */
      candidate_revision: number | null;
      /** Graph */
      graph: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Version */
      policy_version: number | null;
      /** Run Id */
      run_id: string;
    };
    /**
     * RunKind
     * @enum {string}
     */
    RunKind: "RULE" | "AGENT" | "SIMULATION" | "REPLAY" | "SCHEDULE";
    /**
     * RunListItemResponse
     * @description 目录附带同租户策略的当前名称；不改变运行固定版本，关联缺失时为空。
     */
    RunListItemResponse: {
      /** Attempt */
      attempt: number;
      /** Bundle Digest */
      bundle_digest: string;
      /** Business Id */
      business_id: string | null;
      /** Completed At */
      completed_at: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Deadline */
      deadline: string | null;
      /** Effective Result */
      effective_result?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Error */
      error: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Fallback Result */
      fallback_result?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Id */
      id: string;
      /** Kind */
      kind: string;
      /** Mode */
      mode: string;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Name */
      policy_name?: string | null;
      /** Policy Version */
      policy_version: number | null;
      /** Request Id */
      request_id: string;
      /** Request Trace Id */
      request_trace_id: string | null;
      /** Result */
      result: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** @default NONE */
      result_source?: components["schemas"]["ResultSource"];
      rollout?: components["schemas"]["RolloutDecision"] | null;
      /** Scenario */
      scenario: string;
      /** Status */
      status: string;
    };
    /**
     * RunResponse
     * @description 运行状态和业务结果；原始输入/取数/trace 通过独立授权接口。
     */
    RunResponse: {
      /** Attempt */
      attempt: number;
      /** Bundle Digest */
      bundle_digest: string;
      /** Business Id */
      business_id: string | null;
      /** Completed At */
      completed_at: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Deadline */
      deadline: string | null;
      /** Effective Result */
      effective_result?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Error */
      error: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Fallback Result */
      fallback_result?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Id */
      id: string;
      /** Kind */
      kind: string;
      /** Mode */
      mode: string;
      /** Policy Id */
      policy_id: string | null;
      /** Policy Version */
      policy_version: number | null;
      /** Request Id */
      request_id: string;
      /** Request Trace Id */
      request_trace_id: string | null;
      /** Result */
      result: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** @default NONE */
      result_source?: components["schemas"]["ResultSource"];
      rollout?: components["schemas"]["RolloutDecision"] | null;
      /** Scenario */
      scenario: string;
      /** Status */
      status: string;
    };
    /**
     * RunStatus
     * @description 唯一有效状态在持有数据库行锁的用例中转换。
     * @enum {string}
     */
    RunStatus:
      | "QUEUED"
      | "RUNNING"
      | "RETRY_WAIT"
      | "SUCCEEDED"
      | "FAILED"
      | "CANCELLED"
      | "TIMED_OUT"
      | "WAITING_APPROVAL"
      | "RECOVERY_PENDING";
    /**
     * RuntimeEnvironment
     * @description 缺失发行包版本记为 null，不用锁文件猜测实际已安装版本。
     */
    RuntimeEnvironment: {
      /** Bundle Digest */
      bundle_digest?: string | null;
      /** Machine */
      machine: string;
      /** Packages */
      packages: {
        [key: string]: string | null;
      };
      /** Process Id */
      process_id: number;
      /** Python Implementation */
      python_implementation: string;
      /** Python Version */
      python_version: string;
      /** System */
      system: string;
      /** System Release */
      system_release: string;
    };
    /**
     * RuntimePreviewCommand
     * @description 在当前编辑修订上预览 v4 运行解释，不保存或发布任何配置。
     */
    RuntimePreviewCommand: {
      config: components["schemas"]["AgentConfig"];
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * SaveChangeCommand
     * @description 保存完整候选包，检查/审批失效。
     */
    SaveChangeCommand: {
      /** Bundle */
      bundle: {
        [key: string]: unknown;
      };
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * SaveUserTheme
     * @description 根据最后一次读取的主题修订提交完整配置。
     */
    SaveUserTheme: {
      /** Expected Revision */
      expected_revision: number;
      preferences: components["schemas"]["ThemePreferences"];
    };
    /**
     * ScanCursor
     * @description 稳定排序游标；source 必须按事件时间和稳定事件 ID 递增返回。
     */
    ScanCursor: {
      /**
       * Event Id
       * @default
       */
      event_id?: string;
      /**
       * Event Time
       * Format: date-time
       */
      event_time: string;
    };
    /**
     * ScanSpec
     * @description 数据源查询显式绑定 cursor_event_time/cursor_event_id/window_end。
     */
    ScanSpec: {
      /**
       * Batch Size
       * @default 100
       */
      batch_size?: number;
      /** Connection Id */
      connection_id: string;
      /** Connection Revision */
      connection_revision: number;
      initial_cursor: components["schemas"]["ScanCursor"];
      /**
       * Max Batches
       * @default 10
       */
      max_batches?: number;
      operation: components["schemas"]["DataOperation"];
      /**
       * Source Consistency
       * @default watermark
       * @enum {string}
       */
      source_consistency?: "append_only" | "watermark";
    };
    /**
     * ScheduleAnalysisReport
     * @description 计划管理视图，只投影最终报告及草稿引用，不公开会话或 checkpoint。
     */
    ScheduleAnalysisReport: {
      /** Artifacts */
      artifacts?: components["schemas"]["HistoryReportReference"][];
      /**
       * Artifacts Truncated
       * @default false
       */
      artifacts_truncated?: boolean;
      /** Drafts */
      drafts: components["schemas"]["ScheduleDraftReference"][];
      /** Drafts Truncated */
      drafts_truncated: boolean;
      /** Error Code */
      error_code: string | null;
      /** Result */
      result: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Run Id */
      run_id: string;
      /** Schedule Id */
      schedule_id: string;
      /** Schedule Revision */
      schedule_revision: number;
      /** Status */
      status: string;
      /** Trigger Id */
      trigger_id: string;
    };
    /**
     * ScheduleDraftReference
     * @description 本次分析实际产生的草稿引用；审核人应到普通草稿入口读取当前内容。
     */
    ScheduleDraftReference: {
      /** Id */
      id: string;
      /** Policy Id */
      policy_id: string;
      /** Revision */
      revision: number;
      /** Status */
      status: string;
    };
    /**
     * ScheduleParameters
     * @description 固定目标与业务输入；业务编号在启用规则计划时必填，回放可继承来源。
     *
     *     非策略任务和扫描控制计划不伪造编号；扫描事件各自携带编号。身份不来自参数。
     */
    ScheduleParameters: {
      /** Business Id */
      business_id?: string | null;
      /** Candidate Change Id */
      candidate_change_id?: string | null;
      /**
       * Content
       * @default 请分析指定窗口内的数据，形成有证据的报告和待人工审核的规则草稿。
       */
      content?: string;
      /** Payload */
      payload?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Policy Id */
      policy_id?: string | null;
      /** Policy Version */
      policy_version?: number | null;
      /** Profile Id */
      profile_id?: string | null;
      /** Profile Revision */
      profile_revision?: number | null;
      scan?: components["schemas"]["ScanSpec"] | null;
      /** Source Run Id */
      source_run_id?: string | null;
      /**
       * Window Seconds
       * @default 3600
       */
      window_seconds?: number;
    };
    /**
     * ScopedToolOptions
     * @description v4 以具名绑定替代裸 MCP ID；旧协议不能吞掉本对象的新字段。
     */
    ScopedToolOptions: {
      /** Builtin */
      builtin?: string[];
      /** Database Connections */
      database_connections?: components["schemas"]["DatabaseExecutionBinding"][];
      /** Doris Connections */
      doris_connections?: components["schemas"]["DorisBinding"][];
      /** Knowledge Base Ids */
      knowledge_base_ids?: string[];
      /** Mcp Connections */
      mcp_connections?: components["schemas"]["MCPBinding"][];
    };
    /**
     * SdkStorageMetrics
     * @description 本次只读核验的目录和探针结果。不可达或尚未检查的读数保留为空。
     */
    SdkStorageMetrics: {
      /** Checkpoint Readable */
      checkpoint_readable?: boolean | null;
      /** Present Tables */
      present_tables?: number | null;
      /**
       * Required Tables
       * @default 6
       */
      required_tables?: number;
      /** Store Readable */
      store_readable?: boolean | null;
    };
    /**
     * Search
     * @description 检索文本与可选的固定知识库修订。
     */
    Search: {
      /** Query */
      query: string;
      /** Revision */
      revision?: number | null;
    };
    /**
     * SecurityEventPage
     * @description 安全审计的有界分页。
     */
    SecurityEventPage: {
      /** Items */
      items: components["schemas"]["SecurityEventView"][];
      /** Total */
      total: number;
    };
    /**
     * SecurityEventView
     * @description 安全事件公开投影，不包含密码或原始认证输入。
     */
    SecurityEventView: {
      /** Action */
      action: string;
      /** Actor Id */
      actor_id: string | null;
      /** Actor Name */
      actor_name: string | null;
      /** Application Id */
      application_id: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Outcome */
      outcome: string;
      /** Payload */
      payload: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /** Resource Id */
      resource_id: string;
      /** Trace Id */
      trace_id: string | null;
    };
    /**
     * SecurityPolicyView
     * @description 展示适用于所有人工账号的登录 MFA 模式。只有显式本机开发模式允许免验。
     */
    SecurityPolicyView: {
      /**
       * Access Token Seconds
       * @default 3600
       */
      access_token_seconds?: number;
      /**
       * Mfa Mode
       * @default required
       * @enum {string}
       */
      mfa_mode?: "required" | "local_password";
      /**
       * Password Min Length
       * @default 15
       */
      password_min_length?: number;
      /**
       * Reauth Seconds
       * @default 300
       */
      reauth_seconds?: number;
      /**
       * Refresh Token Seconds
       * @default 172800
       */
      refresh_token_seconds?: number;
      /**
       * Revision
       * @default 0
       */
      revision?: number;
      /**
       * Session Absolute Seconds
       * @default 172800
       */
      session_absolute_seconds?: number;
    };
    /**
     * Send
     * @description 请求键在同一逻辑会话内唯一。
     */
    Send: {
      content: components["schemas"]["Body"];
      /**
       * Request Id
       * Format: uuid
       */
      request_id: string;
    };
    /**
     * SendMessageCommand
     * @description 调试可用所见修订 CAS 采用新草稿；省略 CAS 保留旧固定修订协议。
     */
    SendMessageCommand: {
      /**
       * Content
       * @default
       */
      content?: string;
      /** Debug Revision */
      debug_revision?: number | null;
      /** Expected Profile Revision */
      expected_profile_revision?: number | null;
      /** Idempotency Key */
      idempotency_key: string;
      policy_context?: components["schemas"]["AgentPolicyContext"] | null;
      /** Structured Input */
      structured_input?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
    };
    /**
     * SessionPage
     * @description 有界会话分页。
     */
    SessionPage: {
      /** Items */
      items: components["schemas"]["SessionView"][];
      /** Total */
      total: number;
    };
    /**
     * SessionUser
     * @description 登录用户摘要与当前个人安全状态，不公开内部会话数据。
     */
    SessionUser: {
      /** Id */
      id: string;
      /**
       * Is Admin
       * @default false
       */
      is_admin?: boolean;
      /**
       * Kind
       * @default human
       */
      kind?: string;
      /** Mfa Enabled */
      mfa_enabled: boolean;
      /**
       * Mfa Required
       * @default true
       */
      mfa_required?: boolean;
      /** Permissions */
      permissions: string[];
      /**
       * Roles
       * @default []
       */
      roles?: components["schemas"]["ActorRoleSummary"][];
      /**
       * Session Expires At
       * Format: date-time
       */
      session_expires_at: string;
      /** Tenant Id */
      tenant_id: string;
      /** Username */
      username: string;
    };
    /**
     * SessionView
     * @description 本人会话元数据，绝不含令牌或摘要。
     */
    SessionView: {
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /**
       * Expires At
       * Format: date-time
       */
      expires_at: string;
      /** Id */
      id: string;
      /** Ip */
      ip: string | null;
      /** Is Current */
      is_current: boolean;
      /**
       * Last Seen At
       * Format: date-time
       */
      last_seen_at: string;
      /** Revoked At */
      revoked_at: string | null;
      /** User Agent */
      user_agent: string | null;
    };
    /**
     * SetAgentEnabledCommand
     * @description 启停与编辑共用 revision CAS；reason 进入审计，不影响旧运行快照。
     */
    SetAgentEnabledCommand: {
      /** Enabled */
      enabled: boolean;
      /** Expected Revision */
      expected_revision: number;
      /** Reason */
      reason: string;
    };
    /**
     * SetKafkaTriggerEnabledCommand
     * @description 启停使用期望修订，避免旧页面覆盖他人的接入决定。
     */
    SetKafkaTriggerEnabledCommand: {
      /** Enabled */
      enabled: boolean;
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * SetPasswordCommand
     * @description 消费激活/重置专用凭据，不自动登录。
     */
    SetPasswordCommand: {
      /** New Password */
      new_password: string;
      /** Token */
      token: string;
    };
    /**
     * SetWorkflowDomainCommand
     * @description 比较界面读到的原业务域，首轮归类已有流程时显式传空值。
     */
    SetWorkflowDomainCommand: {
      business_domain: components["schemas"]["WorkflowBusinessDomain"];
      expected_business_domain:
        | components["schemas"]["WorkflowBusinessDomain"]
        | null;
    };
    /**
     * SimulationCommand
     * @description 模拟输入与草稿 revision；不能进入线上发布事实。
     */
    SimulationCommand: {
      /** Business Id */
      business_id: string;
      /** Expected Revision */
      expected_revision: number;
      /** Inputs */
      inputs: {
        [key: string]: unknown;
      };
    };
    /**
     * SkillBinding
     * @description 固定 Skill 版本，恢复不会读取最新内容。
     */
    SkillBinding: {
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Revision */
      revision: number;
      /** Skill Id */
      skill_id: string;
    };
    /**
     * SkillResourceScope
     * @description 固定管理范围独立于运行技能绑定；缺省空选不授予维护能力。
     */
    SkillResourceScope: {
      /**
       * Mode
       * @default selected
       * @enum {string}
       */
      mode?: "selected" | "tenant";
      /** Skill Ids */
      skill_ids?: string[];
    };
    /**
     * SkillTextFile
     * @description 不可变附属文本；输入验证与内部包值使用同一字段和路径契约。
     */
    SkillTextFile: {
      /** Content */
      content: string;
      /** Path */
      path: string;
    };
    /**
     * SourceFeatureTime
     * @description 时间路径针对原始响应，窗口边界必须有来源的实际证据。
     */
    SourceFeatureTime: {
      /** Available At Path */
      available_at_path: string;
      /** Event Time Path */
      event_time_path: string;
      /**
       * @description discriminator enum property added by openapi-typescript
       * @enum {string}
       */
      kind: "source";
      /** Watermark Path */
      watermark_path: string;
      /** Window End Path */
      window_end_path?: string | null;
      /** Window Start Path */
      window_start_path?: string | null;
    };
    /**
     * Space
     * @description 平台授权目录项，根 URI 永远由平台推导。
     */
    Space: {
      cleanup_state?: components["schemas"]["CleanupState"] | null;
      /**
       * Description
       * @default
       */
      description?: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Id */
      id: string;
      /** Name */
      name: string;
      /** Revision */
      revision: number;
      /** Root */
      root: string;
    };
    /**
     * Spaces
     * @description 租户范围内的空间分页。
     */
    Spaces: {
      /** Items */
      items: components["schemas"]["Space"][];
      /** Total */
      total: number;
    };
    /**
     * SqlExecutionResult
     * @description 持久执行事实；unknown 禁止自动重发，先凭 execution_id 核验源端状态。
     */
    SqlExecutionResult: {
      /** Affected Rows */
      affected_rows?: number | null;
      /**
       * Captured At
       * Format: date-time
       */
      captured_at: string;
      /** Columns */
      columns?: components["schemas"]["ExecutionColumn"][];
      completion_state: components["schemas"]["CompletionState"];
      /** Connection Revision */
      connection_revision: number;
      /** Credential Generation */
      credential_generation?: string | null;
      /**
       * Elapsed Ms
       * @default 0
       */
      elapsed_ms?: number;
      /** Error Code */
      error_code?: string | null;
      /** Evidence Ref */
      evidence_ref: string;
      /** Execution Id */
      execution_id: string;
      result_kind: components["schemas"]["ExecutionResultKind"];
      /**
       * Returned Rows
       * @default 0
       */
      returned_rows?: number;
      /** @default unknown */
      rowcount_semantics?: components["schemas"]["RowcountSemantics"];
      /** Rows */
      rows?: {
        [key: string]: components["schemas"]["JsonValue"];
      }[];
      /** Source Error Code */
      source_error_code?: number | null;
      /** Source Job Id */
      source_job_id?: string | null;
      /** Source Query Id */
      source_query_id?: string | null;
      /**
       * Truncated
       * @default false
       */
      truncated?: boolean;
    };
    /**
     * StartRolloutCommand
     * @description 仅为所见已批准修订创建灰度版本，首次上线须已有稳定基线。
     */
    StartRolloutCommand: {
      /** Basis Points */
      basis_points: number;
      /** Expected Revision */
      expected_revision: number;
      /** Idempotency Key */
      idempotency_key: string;
    };
    /**
     * State
     * @description 任务的权威状态。
     * @enum {string}
     */
    State:
      | "planned"
      | "in_progress"
      | "waiting"
      | "needs_you"
      | "done"
      | "canceled";
    /**
     * SteerAgentCommand
     * @description 仅提交自然语言纠正；同一运行内同键同文幂等，原文按UTF-8最多8KiB。
     */
    SteerAgentCommand: {
      /** Content */
      content: string;
      /** Idempotency Key */
      idempotency_key: string;
    };
    /**
     * SteeringMessagePage
     * @description 每轮最多64条的有界完整纠正列表，正文复用既有私人消息。
     */
    SteeringMessagePage: {
      /** Items */
      items: components["schemas"]["SteeringMessageView"][];
      /** Total */
      total: number;
    };
    /**
     * SteeringMessageView
     * @description applied只表示已加入持久上下文，不保证模型理解或已执行该指令。
     *
     *     not_applied表示终态未获得加入确认；确认前死亡可能已写checkpoint，不能据此
     *     推断从未注入或自动重发。恢复仍以同一运行的SDK持久游标去重。
     */
    SteeringMessageView: {
      /** Content */
      content: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Run Id */
      run_id: string;
      status: components["schemas"]["SteeringStatus"];
    };
    /**
     * SteeringStatus
     * @enum {string}
     */
    SteeringStatus: "queued" | "applied" | "not_applied";
    /**
     * StructuredPromptOptions
     * @description 显式协议2验证用户值；与历史封装 schema 的目标对象不同。
     */
    StructuredPromptOptions: {
      /**
       * Allowed Variables
       * @default [
       *       "input"
       *     ]
       */
      allowed_variables?: ("input" | "policy_id" | "thread_id" | "scenario")[];
      /** Examples */
      examples?: components["schemas"]["PromptExample"][];
      /**
       * Input Mode
       * @default text
       * @enum {string}
       */
      input_mode?: "text" | "json";
      /** Input Schema */
      input_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      };
      /**
       * Output Mode
       * @default text
       * @enum {string}
       */
      output_mode?: "text" | "json_schema";
      /** Output Schema */
      output_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Protocol Version
       * @default 2
       * @constant
       */
      protocol_version?: 2;
      /**
       * System Prompt
       * @default 你是企业协作助手。基于证据分析，所有规则变更必须人工审核。
       */
      system_prompt?: string;
      /**
       * Task Template
       * @default {input}
       */
      task_template?: string;
    };
    /**
     * SystemComponentStatus
     * @description 单个组件的观测和操作能力；latency_ms 是成功的数据库/Broker 探针耗时。
     */
    SystemComponentStatus: {
      /**
       * Can Initialize
       * @default false
       */
      can_initialize?: boolean;
      /** Detail */
      detail: string;
      key: components["schemas"]["ComponentKey"];
      /** Latency Ms */
      latency_ms?: number | null;
      /** Missing Tables */
      missing_tables?: string[];
      state: components["schemas"]["ComponentState"];
    };
    /**
     * TaskQueue
     * @description Worker 实际消费的三个逻辑队列，优先级分桶属于传输层细节。
     * @enum {string}
     */
    TaskQueue: "rule" | "agent" | "control";
    /**
     * Team
     * @description 角色目录与已授权的可选依赖。
     */
    Team: {
      /** Admin */
      admin: boolean;
      /** Agents */
      agents: components["schemas"]["AgentChoice"][];
      /**
       * Agents Truncated
       * @default false
       */
      agents_truncated?: boolean;
      /** Applications */
      applications: components["schemas"]["Named"][];
      /**
       * Applications Truncated
       * @default false
       */
      applications_truncated?: boolean;
      /** Bots */
      bots: components["schemas"]["ProfileView"][];
      /**
       * Bots Truncated
       * @default false
       */
      bots_truncated?: boolean;
    };
    /**
     * TemporalParameter
     * @description 可信执行时间注入外部源参数；同名用户绑定必须拒绝。
     */
    TemporalParameter: {
      /** Feature */
      feature: string;
      /**
       * Value
       * @enum {string}
       */
      value: "as_of_time" | "window_start" | "window_end";
    };
    /**
     * TestConnectionDraftCommand
     * @description 仅测试未保存配置；不接受连接名称、持久秘密引用或可信身份。
     */
    TestConnectionDraftCommand: {
      config: components["schemas"]["ConnectionConfig"];
      credential?: components["schemas"]["CredentialInput"];
      /**
       * Kind
       * @enum {string}
       */
      kind:
        | "sql"
        | "doris"
        | "postgresql"
        | "sqlserver"
        | "clickhouse"
        | "starrocks"
        | "http"
        | "redis"
        | "kafka";
    };
    /**
     * ThemePreferences
     * @description 主题的完整配置，各项仅接受工作台能够呈现的预设值。
     */
    ThemePreferences: {
      /**
       * Density
       * @enum {string}
       */
      density: "compact" | "comfortable";
      /**
       * Font Size
       * @enum {string}
       */
      font_size: "small" | "standard" | "large";
      /**
       * Layout
       * @enum {string}
       */
      layout: "standard" | "floating" | "wide";
      /**
       * Mode
       * @enum {string}
       */
      mode: "system" | "light" | "dark";
      /**
       * Palette
       * @enum {string}
       */
      palette:
        | "orange"
        | "graphite"
        | "blue"
        | "green"
        | "violet"
        | "rose"
        | "ocean"
        | "aurora"
        | "sunset";
    };
    /**
     * TimetableSpec
     * @description 标准五段 cron；DST 不存在时刻跳过，重复本地时刻只取 fold=0。
     */
    TimetableSpec: {
      /** Cron Expression */
      cron_expression?: string | null;
      /** Interval Seconds */
      interval_seconds?: number | null;
      /**
       * Schedule Type
       * @enum {string}
       */
      schedule_type: "interval" | "cron";
      /**
       * Timezone
       * @default UTC
       */
      timezone?: string;
    };
    Title: string;
    /**
     * TrafficCounts
     * @description 按唯一已受理运行计数，失败及超时均取持久终态。
     */
    TrafficCounts: {
      /**
       * Accepted
       * @default 0
       */
      accepted?: number;
      /**
       * Failed
       * @default 0
       */
      failed?: number;
      /**
       * Timed Out
       * @default 0
       */
      timed_out?: number;
    };
    /**
     * Transition
     * @description 所有状态变更使用所见修订，待确认只能回答或取消。
     */
    Transition: {
      /**
       * Note
       * @default
       */
      note?: string;
      prompt?: components["schemas"]["Question"] | null;
      /** Revision */
      revision: number;
      state: components["schemas"]["State"];
    };
    /**
     * TurnView
     * @description 运行真实状态与消息。
     */
    TurnView: {
      /** Agent Uid */
      agent_uid: string;
      /** Attempt */
      attempt: number;
      /** Content */
      content: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Output */
      output: string;
      /** Status */
      status: string;
      /** Thread Uid */
      thread_uid: string;
      /** Uid */
      uid: string;
    };
    /**
     * UpdateAccount
     * @description 更新资料及可选账号类型；类型变化须锁内验证并撤销旧认证状态。
     */
    UpdateAccount: {
      /** Display Name */
      display_name: string;
      /** Expected Revision */
      expected_revision: number;
      /** Is Admin */
      is_admin?: boolean | null;
    };
    /**
     * UpdateAgentCommand
     * @description CAS 保存；每次保存产生不可变 revision。
     */
    UpdateAgentCommand: {
      config: components["schemas"]["AgentConfig"];
      /** Description */
      description?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name?: string | null;
      /** Visibility */
      visibility?: ("private" | "tenant") | null;
    };
    /**
     * UpdateApplication
     * @description CAS资料与启停；变更不恢复历史凭据或授权。
     */
    UpdateApplication: {
      /** Description */
      description?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name?: string | null;
      /** Owner Id */
      owner_id?: string | null;
      /**
       * Reason
       * @default
       */
      reason?: string;
    };
    /**
     * UpdateArticle
     * @description 按问答条目的修订更新指定字段。
     */
    UpdateArticle: {
      /** Aliases */
      aliases?: string[] | null;
      /** Answer */
      answer?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Question */
      question?: string | null;
      /** Source */
      source?: string | null;
    };
    /**
     * UpdateBase
     * @description 在相同修订下修改知识库基本信息。
     */
    UpdateBase: {
      /** Description */
      description?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name?: string | null;
    };
    /**
     * UpdateCheck
     * @description 仅返回已验签且兼容的发布内容。
     */
    UpdateCheck: {
      /** Available */
      available: boolean;
      /** Current */
      current: string;
      /** Executor Configured */
      executor_configured: boolean;
      progress: components["schemas"]["Progress"] | null;
      release: components["schemas"]["Release"];
      /** Server Configured */
      server_configured: boolean;
    };
    /** UpdateDestinationCommand */
    UpdateDestinationCommand: {
      configuration: components["schemas"]["DestinationConfiguration"];
      /**
       * Description
       * @default
       */
      description?: string;
      /**
       * Enabled
       * @default true
       */
      enabled?: boolean;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name: string;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
    };
    /** UpdateDirectTopicCommand */
    UpdateDirectTopicCommand: {
      connection: components["schemas"]["KafkaConnectionInput"];
      /** Consumer Group */
      consumer_group: string;
      /** Expected Route Revision */
      expected_route_revision: number;
      /** Expected Subscription Revision */
      expected_subscription_revision: number;
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /**
       * Operation Id
       * Format: uuid
       */
      operation_id: string;
      route: components["schemas"]["PreviewMessageRoute"];
      /** Topic */
      topic: string;
    };
    /**
     * UpdateKafkaSubscriptionCommand
     * @description 全部触发器停用后可切换公开连接修订，消费组和位置保持不变。
     */
    UpdateKafkaSubscriptionCommand: {
      /** Connection Revision */
      connection_revision: number;
      /** Expected Revision */
      expected_revision: number;
    };
    /**
     * UpdateKafkaTriggerCommand
     * @description CAS 编辑公开绑定，不得改写已接收消息的匹配集合。
     */
    UpdateKafkaTriggerCommand: {
      /** Connection Id */
      connection_id?: string | null;
      /** Connection Revision */
      connection_revision?: number | null;
      /** Expected Revision */
      expected_revision: number;
      initial_position?: components["schemas"]["InitialPosition"] | null;
      /** Message Schema */
      message_schema?: {
        [key: string]: components["schemas"]["JsonValue"];
      } | null;
      /** Name */
      name?: string | null;
      /** Policy Id */
      policy_id?: string | null;
      routing_rule?: components["schemas"]["MessageRoutingRule"] | null;
      /** Topic */
      topic?: string | null;
    };
    /**
     * UpdateMCPConnectionCommand
     * @description 连接更新产生不可变版本，allowed_tools 为空显式撤销全部远端工具。
     */
    UpdateMCPConnectionCommand: {
      /** Allowed Tools */
      allowed_tools?: string[] | null;
      credential?: components["schemas"]["MCPCredential"] | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name?: string | null;
      /** Transport */
      transport?: ("streamable_http" | "sse") | null;
      /** Url */
      url?: string | null;
    };
    /**
     * UpdateModelConnectionCommand
     * @description CAS 修改模型资产；credential 缺省或 null 均保留密钥，非空值才轮换。
     */
    UpdateModelConnectionCommand: {
      /** Base Url */
      base_url?: string | null;
      capabilities?: components["schemas"]["ModelCapabilityDeclaration"] | null;
      credential?: components["schemas"]["ModelCredential"] | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Model Capabilities */
      model_capabilities?: {
        [key: string]: components["schemas"]["ModelCapabilityDeclaration"];
      } | null;
      /** Model Ids */
      model_ids?: string[] | null;
      /** Name */
      name?: string | null;
      /** Preset Id */
      preset_id?: string | null;
      /** Provider */
      provider?: ("openai" | "openai-compatible" | "anthropic") | null;
    };
    /**
     * UpdateRolloutCommand
     * @description 使用不可变回执的公开 UUID 做 CAS，重传保留原命令和幂等键。
     */
    UpdateRolloutCommand: {
      /**
       * Action
       * @enum {string}
       */
      action: "adjust" | "stop" | "promote";
      /** Basis Points */
      basis_points?: number | null;
      /** Expected Revision Id */
      expected_revision_id: string;
      /** Idempotency Key */
      idempotency_key: string;
      /** Reason */
      reason: string;
    };
    /**
     * UpdateScheduleCommand
     * @description PATCH 只更新出现的字段，最终合并后重新验证完整定义。
     */
    UpdateScheduleCommand: {
      /** Cron Expression */
      cron_expression?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Interval Seconds */
      interval_seconds?: number | null;
      /** Max Attempts */
      max_attempts?: number | null;
      /** Name */
      name?: string | null;
      parameters?: components["schemas"]["ScheduleParameters"] | null;
      /** Schedule Type */
      schedule_type?: ("interval" | "cron") | null;
      /** Target Kind */
      target_kind?:
        | ("RULE_EVALUATION" | "DATA_SCAN" | "AGENT_ANALYSIS" | "REPLAY")
        | null;
      /** Timeout Seconds */
      timeout_seconds?: number | null;
      /** Timezone */
      timezone?: string | null;
      /** Version Mode */
      version_mode?: ("active" | "fixed") | null;
    };
    /**
     * UpdateSecurityPolicy
     * @description CAS更新策略，必须说明原因。
     */
    UpdateSecurityPolicy: {
      /**
       * Access Token Seconds
       * @default 3600
       */
      access_token_seconds?: number;
      /** Expected Revision */
      expected_revision: number;
      /**
       * Password Min Length
       * @default 15
       */
      password_min_length?: number;
      /** Reason */
      reason: string;
      /**
       * Reauth Seconds
       * @default 300
       */
      reauth_seconds?: number;
      /**
       * Refresh Token Seconds
       * @default 172800
       */
      refresh_token_seconds?: number;
      /**
       * Session Absolute Seconds
       * @default 172800
       */
      session_absolute_seconds?: number;
    };
    /**
     * UpdateSkillAssetCommand
     * @description Skill 元数据、启停和内容共用 revision，不能覆盖运行固定的旧内容。
     */
    UpdateSkillAssetCommand: {
      /** Content */
      content?: string | null;
      /** Description */
      description?: string | null;
      /** Enabled */
      enabled?: boolean | null;
      /** Expected Revision */
      expected_revision: number;
      /** Files */
      files?: components["schemas"]["SkillTextFile"][];
      /** Name */
      name?: string | null;
    };
    /**
     * UpdateSkillCommand
     * @description 并发编辑不会覆盖已引用的 Skill 版本。
     */
    UpdateSkillCommand: {
      /** Content */
      content: string;
      /** Expected Revision */
      expected_revision: number;
      /** Files */
      files?: components["schemas"]["SkillTextFile"][];
    };
    /**
     * UpdateStatus
     * @description 允许离线查看配置，进度缺失表示状态未知。
     */
    UpdateStatus: {
      /** Current */
      current: string;
      /** Executor Configured */
      executor_configured: boolean;
      progress: components["schemas"]["Progress"] | null;
      /** Server Configured */
      server_configured: boolean;
    };
    /**
     * UpdateWorkflowTrigger
     * @description 编辑资料及启停必须匹配修订，不覆盖并发更新。
     */
    UpdateWorkflowTrigger: {
      /**
       * Description
       * @default
       */
      description?: string;
      /** Enabled */
      enabled: boolean;
      /** Expected Revision */
      expected_revision: number;
      /** Name */
      name: string;
    };
    /**
     * UserThemeView
     * @description 已提交的主题快照，修订号为零表示账号从未保存偏好。
     */
    UserThemeView: {
      /**
       * @default {
       *       "density": "compact",
       *       "font_size": "standard",
       *       "layout": "standard",
       *       "mode": "system",
       *       "palette": "orange"
       *     }
       */
      preferences: components["schemas"]["ThemePreferences"];
      /** Revision */
      revision: number;
    };
    /** ValidationError */
    ValidationError: {
      /** Context */
      ctx?: Record<string, never>;
      /** Input */
      input?: unknown;
      /** Location */
      loc: (string | number)[];
      /** Message */
      msg: string;
      /** Error Type */
      type: string;
    };
    /** @enum {string} */
    VerificationUrl:
      | "https://auth.openai.com/codex/device"
      | "https://www.kimi.com/code/authorize_device";
    /**
     * VerifyMfaCommand
     * @description 完成已验证密码的短期挑战。
     */
    VerifyMfaCommand: {
      /** Challenge Token */
      challenge_token: string;
      /** Code */
      code?: string | null;
      /** Recovery Code */
      recovery_code?: string | null;
    };
    /**
     * VersionMode
     * @description 重新处理显式选择原版本或当前发布版本。
     * @enum {string}
     */
    VersionMode: "ORIGINAL" | "CURRENT";
    /**
     * VersionResponse
     * @description 已审核的不可变版本，不包含凭据。
     */
    VersionResponse: {
      /** Bundle */
      bundle: {
        [key: string]: unknown;
      };
      /** Content Digest */
      content_digest: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Policy Id */
      policy_id: string;
      /** Version */
      version: number;
    };
    /**
     * View
     * @description 只投影公开字段。
     */
    View: {
      /** Uid */
      uid: string;
    };
    /**
     * WorkerLoad
     * @description 本副本消费循环采样时已开始执行的任务数，以及当时执行池提供的并发槽位。
     */
    WorkerLoad: {
      /** Active Tasks */
      active_tasks: number;
      /** Pool Slots */
      pool_slots?: number | null;
    };
    /**
     * WorkflowBusinessDomain
     * @description 通用业务域分类，API 与前端共用这份枚举。
     * @enum {string}
     */
    WorkflowBusinessDomain:
      | "account"
      | "crm"
      | "promotion"
      | "order"
      | "transaction"
      | "wallet"
      | "support"
      | "affiliate"
      | "credit";
    /**
     * WorkflowEntries
     * @description 按入口类型限制返回量；完整管理目录由独立模块提供。
     */
    WorkflowEntries: {
      /** Items */
      items?: components["schemas"]["WorkflowEntry"][];
      /** Total */
      total: number;
    };
    /**
     * WorkflowEntry
     * @description 画布展示的已绑定入口，仅包含公开身份、名称及启停事实。
     */
    WorkflowEntry: {
      /** Enabled */
      enabled: boolean;
      /** Id */
      id: string;
      /**
       * Kind
       * @enum {string}
       */
      kind: "schedule" | "kafka" | "http" | "websocket";
      /** Name */
      name: string;
    };
    /**
     * WorkflowOperation
     * @description 操作日志只输出身份、动作、结果与时间，不携带候选正文。
     */
    WorkflowOperation: {
      /** Action */
      action: string;
      /** Actor */
      actor: string | null;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Id */
      id: string;
      /** Outcome */
      outcome: string;
    };
    /**
     * WorkflowStateCommand
     * @description 状态修改必须携带所见版本与状态修订，失败后重读而不覆盖他人操作。
     */
    WorkflowStateCommand: {
      /** Expected Active Version */
      expected_active_version: number;
      /** Expected Revision */
      expected_revision: number;
      /** Paused */
      paused: boolean;
      /** Reason */
      reason: string;
    };
    /**
     * WorkflowStatus
     * @description 流程展示状态；草稿变更不覆盖当前正式发布状态。
     * @enum {string}
     */
    WorkflowStatus: "UNPUBLISHED" | "PUBLISHED" | "PAUSED";
    /**
     * WorkflowTriggerPage
     * @description 分页前过滤类别与租户。
     */
    WorkflowTriggerPage: {
      /** Items */
      items: components["schemas"]["WorkflowTriggerView"][];
      /** Total */
      total: number;
    };
    /**
     * WorkflowTriggerView
     * @description 仅投影公开配置和服务端计算的调用地址。
     */
    WorkflowTriggerView: {
      /** Application Id */
      application_id: string;
      /** Application Name */
      application_name: string;
      /**
       * Created At
       * Format: date-time
       */
      created_at: string;
      /** Description */
      description: string;
      /** Enabled */
      enabled: boolean;
      /** Endpoint */
      endpoint: string;
      /** Id */
      id: string;
      /**
       * Kind
       * @enum {string}
       */
      kind: "HTTP" | "WEBSOCKET";
      /** Name */
      name: string;
      /** Policy Id */
      policy_id: string;
      /** Policy Name */
      policy_name: string;
      /** Revision */
      revision: number;
      /**
       * Updated At
       * Format: date-time
       */
      updated_at: string;
    };
    /**
     * Workspace
     * @description 详情只包含个人会话，外部应用任务不可混入。
     */
    Workspace: {
      /** Chats */
      chats: components["schemas"]["ChatView"][];
      /**
       * Chats Truncated
       * @default false
       */
      chats_truncated?: boolean;
      /** Items */
      items: components["schemas"]["ItemView"][];
      /**
       * Items Truncated
       * @default false
       */
      items_truncated?: boolean;
      /** Memories */
      memories: components["schemas"]["MemoryView"][];
      /**
       * Memories Truncated
       * @default false
       */
      memories_truncated?: boolean;
      /** Remotes */
      remotes: components["schemas"]["Named"][];
      /**
       * Remotes Truncated
       * @default false
       */
      remotes_truncated?: boolean;
    };
    /**
     * WorkspaceOptions
     * @description 只作用于 SDK StateBackend；不提供主机路径、shell 或共享文件系统。
     */
    WorkspaceOptions: {
      /**
       * Mode
       * @enum {string}
       */
      mode: "thread_draft" | "read_only";
    };
  };
  responses: never;
  parameters: never;
  requestBodies: never;
  headers: never;
  pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
  accounts_admin_platform_accounts_get: {
    parameters: {
      query?: {
        enabled?: boolean | null;
        is_admin?: boolean | null;
        limit?: number;
        mfa_enabled?: boolean | null;
        offset?: number;
        search?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_account_admin_platform_accounts_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateAccount"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountCreated"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  account_admin_platform_accounts__account_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_account_admin_platform_accounts__account_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateAccount"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  disable_account_admin_platform_accounts__account_id__disable_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["AccountAction"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  enable_account_admin_platform_accounts__account_id__enable_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["AccountAction"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  recover_mfa_admin_platform_accounts__account_id__recover_mfa_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ResetAccountPassword"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountMfaRecovery"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  reset_password_admin_platform_accounts__account_id__reset_password_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        account_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ResetAccountPassword"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AccountReset"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  connections_admin_platform_agent_cli_connections_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  connect_admin_platform_agent_cli_connections_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliConnect"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliReceipt"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  replace_key_admin_platform_agent_cli_connections__asset_id__api_key_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliRotateKey"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliReceipt"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  check_admin_platform_agent_cli_connections__asset_id__check_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliRevision"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliCheck"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  enabled_admin_platform_agent_cli_connections__asset_id__enabled_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliToggle"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliConnection"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  upgrade_admin_platform_agent_cli_connections__asset_id__upgrade_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliUpgrade"];
      };
    };
    responses: {
      /** @description 逐行发送 CliProgress，最终回执表示提交事实 */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/x-ndjson": components["schemas"]["CliProgress"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  verify_admin_platform_agent_cli_connections__asset_id__verify_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CliRevision"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliHealth"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  begin_login_admin_platform_agent_cli_logins_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["LoginRequest"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  poll_login_admin_platform_agent_cli_logins__login_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        login_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  cancel_login_admin_platform_agent_cli_logins__login_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        login_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  finish_login_admin_platform_agent_cli_logins__login_id__finish_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        login_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliReceipt"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  presets_admin_platform_agent_cli_presets_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CliPreset"][];
        };
      };
    };
  };
  database_resources_admin_platform_agent_resources_database_get: {
    parameters: {
      query?: {
        connection_id?: string | null;
        limit?: number;
        offset?: number;
        revision?: number | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DatabaseResourcePage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  doris_resources_admin_platform_agent_resources_doris_get: {
    parameters: {
      query?: {
        connection_id?: string | null;
        limit?: number;
        offset?: number;
        revision?: number | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  run_detail_admin_platform_agent_runs__run_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AgentRunDetail"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  cancel_admin_platform_agent_runs__run_id__cancel_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  events_admin_platform_agent_runs__run_id__events_get: {
    parameters: {
      query?: never;
      header?: {
        "last-event-id"?: string | null;
      };
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": unknown;
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  event_page_admin_platform_agent_runs__run_id__events_page_get: {
    parameters: {
      query?: {
        after?: number;
        kind?: components["schemas"]["AgentEventHistoryKind"];
        limit?: number;
      };
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AgentEventPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  resume_admin_platform_agent_runs__run_id__resume_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ResumeAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  steering_messages_admin_platform_agent_runs__run_id__steering_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SteeringMessagePage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  steer_admin_platform_agent_runs__run_id__steering_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SteerAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SteeringMessageView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  run_usage_admin_platform_agent_runs__run_id__usage_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AgentUsageView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  threads_admin_platform_agent_threads_get: {
    parameters: {
      query?: {
        change_id?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        profile_id?: string | null;
        thread_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_thread_admin_platform_agent_threads_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateThreadCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  messages_admin_platform_agent_threads__thread_id__messages_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  send_admin_platform_agent_threads__thread_id__messages_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SendMessageCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  message_page_admin_platform_agent_threads__thread_id__messages_page_get: {
    parameters: {
      query?: {
        /** @description 当前会话消息UUID；读取它之后最早的一页，不含此消息，用于补齐新消息 */
        after?: string | null;
        /** @description 当前会话消息UUID；读取它之前最近的一页，不含此消息 */
        before?: string | null;
        limit?: number;
      };
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AgentMessagePage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  adopt_profile_revision_admin_platform_agent_threads__thread_id__profile_revision_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["AdoptProfileRevisionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  purge_status_admin_platform_agent_threads__thread_id__purge_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  request_purge_admin_platform_agent_threads__thread_id__purge_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        thread_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["PurgeThreadCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  builtin_tools_admin_platform_agent_tools_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
    };
  };
  profiles_admin_platform_agents_get: {
    parameters: {
      query?: {
        include_deleted?: boolean;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        profile_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_agents_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  detail_admin_platform_agents__profile_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_admin_platform_agents__profile_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeleteAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_agents__profile_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  copy_profile_admin_platform_agents__profile_id__copies_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CopyAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  config_diff_admin_platform_agents__profile_id__diff_get: {
    parameters: {
      query: {
        from_revision: number;
        to_revision: number;
      };
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  set_enabled_admin_platform_agents__profile_id__enabled_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SetAgentEnabledCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_admin_platform_agents__profile_id__prompt_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["PromptPreviewCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  publish_admin_platform_agents__profile_id__publish_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["agent_platform__modules__agents__schemas__RevisionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  rollback_admin_platform_agents__profile_id__rollback_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RollbackAgentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  profile_runs_admin_platform_agents__profile_id__runs_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        profile_revision?: number | null;
        status?: components["schemas"]["RunStatus"] | null;
      };
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["AgentRunHistoryPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  runtime_preview_admin_platform_agents__profile_id__runtime_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RuntimePreviewCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  versions_admin_platform_agents__profile_id__versions_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        published?: boolean | null;
      };
      header?: never;
      path: {
        profile_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  version_admin_platform_agents__profile_id__versions__revision__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        profile_id: string;
        revision: number;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  applications_admin_platform_applications_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ApplicationPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_application_admin_platform_applications_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateApplication"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ApplicationView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  application_admin_platform_applications__application_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        application_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ApplicationView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_application_admin_platform_applications__application_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        application_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateApplication"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ApplicationView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  credential_history_admin_platform_applications__application_id__credentials_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        application_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CredentialPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  credentials_admin_platform_applications__application_id__credentials_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        application_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["IssueCredential"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CredentialIssued"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  revoke_admin_platform_applications__application_id__credentials__credential_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        application_id: string;
        credential_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  audits_admin_platform_audits_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        resource_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  activate_admin_platform_auth_activate_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SetPasswordCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  revoke_key_admin_platform_auth_api_keys__key_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        key_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  csrf_admin_platform_auth_csrf_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["CsrfView"];
        };
      };
    };
  };
  create_identity_admin_platform_auth_identities_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateIdentityCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Actor"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  issue_key_admin_platform_auth_identities__identity_id__api_keys_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identity_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: string;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  login_admin_platform_auth_login_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["LoginCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json":
            | components["schemas"]["LoginComplete"]
            | components["schemas"]["MfaRequired"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  logout_admin_platform_auth_logout_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
    };
  };
  logout_all_admin_platform_auth_logout_all_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
    };
  };
  me_admin_platform_auth_me_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MeView"];
        };
      };
    };
  };
  read_theme_admin_platform_auth_me_theme_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["UserThemeView"];
        };
      };
    };
  };
  save_theme_admin_platform_auth_me_theme_put: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SaveUserTheme"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["UserThemeView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  confirm_admin_platform_auth_mfa_confirm_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ConfirmEnrollmentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginComplete"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  disable_admin_platform_auth_mfa_disable_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DisableFactorCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginComplete"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  enroll_admin_platform_auth_mfa_enroll_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["EnrollmentCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["EnrollmentView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  recover_mfa_admin_platform_auth_mfa_recover_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RecoverMfaCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  verify_mfa_admin_platform_auth_mfa_verify_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["VerifyMfaCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginComplete"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  password_admin_platform_auth_password_put: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ChangePasswordCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  reauthenticate_admin_platform_auth_reauthenticate_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ReauthenticateCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Reauthenticated"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  refresh_admin_platform_auth_refresh_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LoginComplete"];
        };
      };
    };
  };
  reset_password_admin_platform_auth_reset_password_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SetPasswordCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  activity_admin_platform_auth_session_activity_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
    };
  };
  sessions_admin_platform_auth_sessions_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SessionPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  revoke_session_admin_platform_auth_sessions__session_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        session_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  setup_status_admin_platform_auth_setup_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ConsoleSetupStatus"];
        };
      };
    };
  };
  setup_console_admin_platform_auth_setup_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ConfigureAdministrator"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Completed"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  team_admin_platform_bots_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Team"];
        };
      };
    };
  };
  create_admin_platform_bots_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["BotInput"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  workspace_admin_platform_bots__uid__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Workspace"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_bots__uid__put: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["BotInput"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  archive_admin_platform_bots__uid__delete: {
    parameters: {
      query: {
        revision: number;
      };
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_admin_platform_bots__uid__agent_json_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Card"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  chat_admin_platform_bots__uid__chats_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ChatInput"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  history_admin_platform_bots__uid__chats__chat_uid__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        chat_uid: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["History"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delegate_admin_platform_bots__uid__chats__chat_uid__delegate_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        chat_uid: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Dispatch"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  send_admin_platform_bots__uid__chats__chat_uid__send_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        chat_uid: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Send"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  change_admin_platform_bots__uid__items__item__post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        item: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Transition"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  add_memory_admin_platform_bots__uid__memories_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MemoryInput"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  edit_memory_admin_platform_bots__uid__memories__record__put: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        record: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MemoryInput"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  forget_admin_platform_bots__uid__memories__record__delete: {
    parameters: {
      query: {
        revision: number;
      };
      header?: never;
      path: {
        record: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  register_admin_platform_bots__uid__remotes_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Register"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["View"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  disable_admin_platform_bots__uid__remotes__remote__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        remote: string;
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      204: {
        headers: {
          [name: string]: unknown;
        };
        content?: never;
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  changes_admin_platform_changes_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        status?: components["schemas"]["ChangeStatus"] | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_ChangeResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  change_admin_platform_changes__change_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  save_change_admin_platform_changes__change_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SaveChangeCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  approve_admin_platform_changes__change_id__approve_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["agent_platform__modules__changes__schemas__RevisionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  check_admin_platform_changes__change_id__check_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CheckCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  diff_admin_platform_changes__change_id__diff_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  review_history_admin_platform_changes__change_id__history_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ReviewHistoryResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_admin_platform_changes__change_id__kafka_input_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["KafkaInputPreviewCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaInputPreviewResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  sources_admin_platform_changes__change_id__kafka_input_sources_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaInputSourcePage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  source_admin_platform_changes__change_id__kafka_input_sources__trigger_id__get: {
    parameters: {
      query: {
        revision: number;
      };
      header?: never;
      path: {
        change_id: string;
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaInputSourceResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  publish_admin_platform_changes__change_id__publish_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["PublishCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PublicationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  reject_admin_platform_changes__change_id__reject_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RejectCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  start_rollout_admin_platform_changes__change_id__rollout_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["StartRolloutCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PublicationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  simulate_admin_platform_changes__change_id__simulate_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SimulationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  submit_review_admin_platform_changes__change_id__submit_review_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        change_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["agent_platform__modules__changes__schemas__RevisionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_connections_admin_platform_connections_get: {
    parameters: {
      query?: {
        category?: ("database" | "http") | null;
        include_deleted?: boolean;
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_connections_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_admin_platform_connections__connection_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_admin_platform_connections__connection_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeleteConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_state_admin_platform_connections__connection_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ConnectionStateCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  grant_doris_admin_platform_connections__connection_id__doris_grants_put: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DorisGrantCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  metrics_admin_platform_connections__connection_id__metrics_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  history_admin_platform_connections__connection_id__revisions_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  revise_admin_platform_connections__connection_id__revisions_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ReviseConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  rotate_admin_platform_connections__connection_id__rotate_credential_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RotateCredentialCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  test_admin_platform_connections__connection_id__test_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        connection_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  test_draft_admin_platform_connections_test_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["TestConnectionDraftCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ConnectionProbeResult"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_receipts_admin_platform_database_executions_get: {
    parameters: {
      query: {
        limit?: number;
        offset?: number;
        run_id: string;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DatabaseExecutionReceiptPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_receipt_admin_platform_database_executions__execution_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        execution_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DatabaseExecutionReceiptView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  deliveries_admin_platform_deliveries_get: {
    parameters: {
      query?: {
        destination_id?: string | null;
        end_at?: string | null;
        kind?: ("kafka" | "http" | "websocket" | "redis" | "mysql") | null;
        limit?: number;
        message?: string | null;
        offset?: number;
        policy_id?: string | null;
        run_id?: string | null;
        start_at?: string | null;
        status?: components["schemas"]["DeliveryStatus"] | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_DeliverySummary_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delivery_admin_platform_deliveries__identifier__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DeliveryDetail"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  attempts_admin_platform_deliveries__identifier__attempts_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_DeliveryAttemptResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  retry_admin_platform_deliveries__identifier__retry_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RetryDeliveryCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DeliverySummary"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  channels_admin_platform_deliveries_channels_get: {
    parameters: {
      query: {
        kind: "kafka" | "http" | "websocket";
        limit?: number;
        offset?: number;
        policy_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChannelPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  destinations_admin_platform_delivery_destinations_get: {
    parameters: {
      query?: {
        enabled?: boolean | null;
        kind?: ("kafka" | "http" | "websocket") | null;
        limit?: number;
        name?: string | null;
        offset?: number;
        show_deleted?: boolean;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_DestinationResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_delivery_destinations_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateDestinationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_admin_platform_delivery_destinations__identifier__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_delivery_destinations__identifier__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateDestinationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_admin_platform_delivery_destinations__identifier__delete_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DestinationDeleteCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  enabled_admin_platform_delivery_destinations__identifier__enabled_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DestinationStateCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  history_admin_platform_delivery_destinations__identifier__history_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationHistoryPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  restore_admin_platform_delivery_destinations__identifier__restore_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        identifier: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DestinationDeleteCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DestinationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_logs_admin_platform_diagnostics_logs_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": string[];
        };
      };
    };
  };
  download_log_admin_platform_diagnostics_logs_download_get: {
    parameters: {
      query: {
        file: string;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/x-ndjson": string;
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  search_logs_admin_platform_diagnostics_logs_search_get: {
    parameters: {
      query: {
        before?: number | null;
        file: string;
        keyword?: string | null;
        level?: ("DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL") | null;
        limit?: number;
        trace_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["LogPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  evaluations_admin_platform_evaluations_get: {
    parameters: {
      query: {
        business_id: string;
        limit?: number;
        offset?: number;
        scenario: string;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_RunResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  evaluate_admin_platform_evaluations_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["EvaluationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  run_admin_platform_evaluations__run_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trace_admin_platform_evaluations__run_id__trace_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  latest_evaluation_admin_platform_evaluations_latest_get: {
    parameters: {
      query: {
        business_id: string;
        scenario: string;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_run_reports_admin_platform_history_agent_runs__run_id__reports_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HistoryReportPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_report_admin_platform_history_reports__report_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        report_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HistoryReportDocument"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_direct_topic_admin_platform_kafka_direct_topics_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateDirectTopicCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DirectTopicConfigurationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  direct_topic_operation_admin_platform_kafka_direct_topics_operations__operation_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        operation_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DirectTopicConfigurationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_direct_topic_admin_platform_kafka_direct_topics_routes__route_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        route_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateDirectTopicCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DirectTopicConfigurationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  messages_admin_platform_kafka_messages_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  message_admin_platform_kafka_messages__message_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  attempts_admin_platform_kafka_messages__message_id__attempts_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageAttemptResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  operations_admin_platform_kafka_messages__message_id__operations_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageOperationResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  payload_admin_platform_kafka_messages__message_id__payload_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePayloadResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  replay_admin_platform_kafka_messages__message_id__replay_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageReplayCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  reprocess_admin_platform_kafka_messages__message_id__reprocess_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageReprocessCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  retry_admin_platform_kafka_messages__message_id__retry_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageOperationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  message_routes_admin_platform_kafka_messages__message_id__routes_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path: {
        message_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageRouteResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  route_attempts_admin_platform_kafka_messages__message_id__routes__route_id__attempts_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path: {
        message_id: string;
        route_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageAttemptResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  replay_route_admin_platform_kafka_messages__message_id__routes__route_id__replay_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
        route_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageReplayCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  reprocess_route_admin_platform_kafka_messages__message_id__routes__route_id__reprocess_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
        route_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageReprocessCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  retry_route_admin_platform_kafka_messages__message_id__routes__route_id__retry_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        message_id: string;
        route_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MessageOperationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageOperationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  statistics_admin_platform_kafka_messages_statistics_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageStatistics"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_routes_admin_platform_kafka_routing_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["PreviewMessageRoutesCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessageRoutesPreviewResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  subscriptions_admin_platform_kafka_subscriptions_get: {
    parameters: {
      query?: {
        connection_id?: string | null;
        enabled?: boolean | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        topic?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_KafkaSubscriptionResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_subscription_admin_platform_kafka_subscriptions__subscription_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        subscription_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateKafkaSubscriptionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaSubscriptionResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  direct_topic_source_admin_platform_kafka_subscriptions__subscription_id__connection_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        subscription_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["DirectTopicConnectionResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_topic_routes_admin_platform_kafka_topic_routes_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateTopicRoutesCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_KafkaTriggerResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  triggers_admin_platform_kafka_triggers_get: {
    parameters: {
      query?: {
        connection_id?: string | null;
        enabled?: boolean | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        topic?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_KafkaTriggerResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_trigger_admin_platform_kafka_triggers_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateKafkaTriggerCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaTriggerResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trigger_admin_platform_kafka_triggers__trigger_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaTriggerResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_trigger_admin_platform_kafka_triggers__trigger_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateKafkaTriggerCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaTriggerResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trigger_enabled_admin_platform_kafka_triggers__trigger_id__enabled_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SetKafkaTriggerEnabledCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["KafkaTriggerResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trigger_revisions_admin_platform_kafka_triggers__trigger_id__revisions_get: {
    parameters: {
      query?: {
        connection_id?: string | null;
        enabled?: boolean | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        topic?: string | null;
      };
      header?: never;
      path: {
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_KafkaTriggerRevisionResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  bases_admin_platform_knowledge_bases_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        q?: string;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_knowledge_bases_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateBase"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  detail_admin_platform_knowledge_bases__base_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  remove_admin_platform_knowledge_bases__base_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ExpectedRevision"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_knowledge_bases__base_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateBase"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  articles_admin_platform_knowledge_bases__base_id__articles_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        q?: string;
        revision?: number | null;
      };
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_article_admin_platform_knowledge_bases__base_id__articles_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateArticle"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  article_admin_platform_knowledge_bases__base_id__articles__article_id__get: {
    parameters: {
      query?: {
        revision?: number | null;
      };
      header?: never;
      path: {
        article_id: string;
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  remove_article_admin_platform_knowledge_bases__base_id__articles__article_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        article_id: string;
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ExpectedRevision"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_article_admin_platform_knowledge_bases__base_id__articles__article_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        article_id: string;
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateArticle"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  search_admin_platform_knowledge_bases__base_id__search_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Search"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  versions_admin_platform_knowledge_bases__base_id__versions_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_spaces_admin_platform_knowledge_bases_spaces_get: {
    parameters: {
      query?: {
        include_cleanup?: boolean;
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Spaces"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_space_admin_platform_knowledge_bases_spaces_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateBase"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Space"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  space_admin_platform_knowledge_bases_spaces__base_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Space"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_space_admin_platform_knowledge_bases_spaces__base_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ExpectedRevision"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Space"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  edit_space_admin_platform_knowledge_bases_spaces__base_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateBase"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Space"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  browse_admin_platform_knowledge_bases_spaces__base_id__browse_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Browse"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Listing"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  retry_cleanup_admin_platform_knowledge_bases_spaces__base_id__cleanup_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Space"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  content_admin_platform_knowledge_bases_spaces__base_id__content_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ReadLayer"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Preview"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  upload_admin_platform_knowledge_bases_spaces__base_id__documents_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Document"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Imported"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  remove_resource_admin_platform_knowledge_bases_spaces__base_id__documents_delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RemoveResource"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": unknown;
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  find_admin_platform_knowledge_bases_spaces__base_id__search_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        base_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["Find"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Hit"][];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  health_admin_platform_knowledge_bases_spaces_health_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Health"];
        };
      };
    };
  };
  mcps_admin_platform_mcp_connections_get: {
    parameters: {
      query?: {
        include_deleted?: boolean;
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_mcp_admin_platform_mcp_connections_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["MCPConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  mcp_detail_admin_platform_mcp_connections__asset_id__get: {
    parameters: {
      query?: {
        metadata_only?: boolean;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_asset_admin_platform_mcp_connections__asset_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeleteAssetCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_mcp_admin_platform_mcp_connections__asset_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateMCPConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  mcp_catalog_admin_platform_mcp_connections__asset_id__catalog_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        revision?: number | null;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  test_mcp_admin_platform_mcp_connections__asset_id__test_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  mcp_connections_version_options_admin_platform_mcp_connections__asset_id__version_options_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  mcp_versions_admin_platform_mcp_connections__asset_id__versions_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  mcp_connections_version_detail_admin_platform_mcp_connections__asset_id__versions__revision__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
        revision: number;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  default_mcp_detail_admin_platform_mcp_connections_default_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["GrafanaConnectionInfo"];
        };
      };
    };
  };
  test_default_mcp_admin_platform_mcp_connections_default_test_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MCPDiscoveryResult"];
        };
      };
    };
  };
  models_admin_platform_model_connections_get: {
    parameters: {
      query?: {
        include_cli?: boolean;
        include_deleted?: boolean;
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_model_admin_platform_model_connections_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ModelConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_admin_platform_model_connections__asset_id__get: {
    parameters: {
      query?: {
        metadata_only?: boolean;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_asset_admin_platform_model_connections__asset_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeleteAssetCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_model_admin_platform_model_connections__asset_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateModelConnectionCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_catalog_admin_platform_model_connections__asset_id__catalog_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
        revision?: number | null;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  test_model_admin_platform_model_connections__asset_id__test_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: {
      content: {
        "application/json": components["schemas"]["ModelProbeCommand"] | null;
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_connections_version_options_admin_platform_model_connections__asset_id__version_options_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_versions_admin_platform_model_connections__asset_id__versions_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_connections_version_detail_admin_platform_model_connections__asset_id__versions__revision__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
        revision: number;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  model_providers_admin_platform_model_providers_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ModelProviderList"];
        };
      };
    };
  };
  openrouter_models_admin_platform_model_providers_openrouter_models_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PublicModelDirectory"];
        };
      };
    };
  };
  policies_admin_platform_policies_get: {
    parameters: {
      query?: {
        business?: string | null;
        business_domain?:
          | components["schemas"]["WorkflowBusinessDomain"]
          | null;
        include_deleted?: boolean;
        limit?: number;
        name?: string | null;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_PolicyResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_policy_admin_platform_policies_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreatePolicyCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  policy_admin_platform_policies__policy_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_policy_admin_platform_policies__policy_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeletePolicyCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  set_workflow_domain_admin_platform_policies__policy_id__business_domain_patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["SetWorkflowDomainCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_change_admin_platform_policies__policy_id__changes_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateChangeCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ChangeResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  workflow_entrypoints_admin_platform_policies__policy_id__entrypoints_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["WorkflowEntries"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  workflow_operations_admin_platform_policies__policy_id__operations_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_WorkflowOperation_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  restore_policy_admin_platform_policies__policy_id__restore_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RestorePolicyCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  rollback_admin_platform_policies__policy_id__rollback_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RollbackCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PublicationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  policy_rollout_admin_platform_policies__policy_id__rollout_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RolloutOverview"] | null;
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_rollout_admin_platform_policies__policy_id__rollout_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateRolloutCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PublicationResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  set_workflow_state_admin_platform_policies__policy_id__state_patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["WorkflowStateCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  versions_admin_platform_policies__policy_id__versions_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_VersionResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  tools_admin_platform_policy_llm_tools_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PolicyToolCatalog"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  replay_admin_platform_replays_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ReplayCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  report_admin_platform_replays__run_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_ruleset_node_admin_platform_rulesets_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["RuleSetPreviewCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RuleSetPreviewResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  runs_admin_platform_runs_get: {
    parameters: {
      query?: {
        business_id?: string | null;
        kind?: components["schemas"]["RunKind"] | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        status?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_RunListItemResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  run_admin_platform_runs__run_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  attempts_admin_platform_runs__run_id__attempts_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["PageResponse_RunAttemptResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  cancel_admin_platform_runs__run_id__cancel_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  graph_admin_platform_runs__run_id__graph_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["RunGraphResponse"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  run_messages_admin_platform_runs__run_id__messages_get: {
    parameters: {
      query?: {
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        route_id?: string | null;
        source_id?: string | null;
        status?: string | null;
        topic?: string | null;
        trigger_id?: string | null;
        unclassified?: boolean;
      };
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["MessagePage_MessageResponse_"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  snapshots_admin_platform_runs__run_id__snapshots_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trace_admin_platform_runs__run_id__trace_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  list_schedules_admin_platform_schedules_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_schedules_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateScheduleCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_admin_platform_schedules__schedule_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_schedules__schedule_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateScheduleCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  pause_admin_platform_schedules__schedule_id__pause_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  resume_admin_platform_schedules__schedule_id__resume_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  trigger_admin_platform_schedules__schedule_id__trigger_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ManualTriggerCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  history_admin_platform_schedules__schedule_id__triggers_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        schedule_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  report_admin_platform_schedules__schedule_id__triggers__trigger_id__report_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        schedule_id: string;
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ScheduleAnalysisReport"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  artifact_admin_platform_schedules__schedule_id__triggers__trigger_id__reports__report_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        report_id: string;
        schedule_id: string;
        trigger_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HistoryReportDocument"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  preview_admin_platform_schedules_preview_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["TimetableSpec"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  events_admin_platform_security_events_get: {
    parameters: {
      query?: {
        action?: string | null;
        actor_id?: string | null;
        application_id?: string | null;
        created_from?: string | null;
        created_to?: string | null;
        limit?: number;
        offset?: number;
        outcome?: ("success" | "failure" | "rejected") | null;
        trace_id?: string | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SecurityEventPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  policy_admin_platform_security_policy_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SecurityPolicyView"];
        };
      };
    };
  };
  update_policy_admin_platform_security_policy_put: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateSecurityPolicy"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SecurityPolicyView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  skills_admin_platform_skills_get: {
    parameters: {
      query?: {
        include_deleted?: boolean;
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_skill_admin_platform_skills_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateSkillCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  skill_admin_platform_skills__asset_id__get: {
    parameters: {
      query?: {
        metadata_only?: boolean;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  delete_asset_admin_platform_skills__asset_id__delete: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["DeleteAssetCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_skill_asset_admin_platform_skills__asset_id__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateSkillAssetCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  revise_skill_admin_platform_skills__asset_id__revisions_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateSkillCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  skills_version_options_admin_platform_skills__asset_id__version_options_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  skill_versions_admin_platform_skills__asset_id__versions_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  skills_version_detail_admin_platform_skills__asset_id__versions__revision__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        asset_id: string;
        revision: number;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  components_admin_platform_system_components_get: {
    parameters: {
      query?: {
        include_async_roles?: boolean;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ComponentStatusReport"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  initialize_agent_persistence_admin_platform_system_components_agent_persistence_initialize_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["SystemComponentStatus"];
        };
      };
    };
  };
  apply_update_admin_platform_system_updates_apply_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ApplyUpdate"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Progress"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  check_update_admin_platform_system_updates_check_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["UpdateCheck"];
        };
      };
    };
  };
  update_status_admin_platform_system_updates_status_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["UpdateStatus"];
        };
      };
    };
  };
  directory_admin_platform_workflow_triggers_get: {
    parameters: {
      query: {
        kind: "HTTP" | "WEBSOCKET";
        limit?: number;
        offset?: number;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["WorkflowTriggerPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  create_admin_platform_workflow_triggers_post: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["CreateWorkflowTrigger"];
      };
    };
    responses: {
      /** @description Successful Response */
      201: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["WorkflowTriggerView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  detail_admin_platform_workflow_triggers__uid__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["WorkflowTriggerView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  update_admin_platform_workflow_triggers__uid__patch: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["UpdateWorkflowTrigger"];
      };
    };
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["WorkflowTriggerView"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  history_admin_platform_workflow_triggers__uid__runs_get: {
    parameters: {
      query?: {
        limit?: number;
        offset?: number;
      };
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: unknown;
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  live_health_live_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: string;
          };
        };
      };
    };
  };
  ready_health_ready_get: {
    parameters: {
      query?: never;
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: string;
          };
        };
      };
    };
  };
  rpc_rpc_api_platform_a2a_bots__bot_uid__post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        bot_uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  discover_rpc_api_platform_a2a_bots__bot_uid__agent_json_get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        bot_uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["Card"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  send_rpc_api_platform_a2a_bots__bot_uid__tasks_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        bot_uid: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  get_rpc_api_platform_a2a_bots__bot_uid__tasks__task_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        bot_uid: string;
        task_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  cancel_rpc_api_platform_a2a_bots__bot_uid__tasks__task_id__cancel_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        bot_uid: string;
        task_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": {
            [key: string]: components["schemas"]["JsonValue"];
          };
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  evaluations_rpc_api_platform_evaluations_get: {
    parameters: {
      query?: {
        business_id?: string | null;
        limit?: number;
        offset?: number;
        policy_id?: string | null;
        request_id?: string | null;
        status?: components["schemas"]["RunStatus"] | null;
      };
      header?: never;
      path?: never;
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["EvaluationPage"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  evaluation_rpc_api_platform_evaluations__run_id__get: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        run_id: string;
      };
      cookie?: never;
    };
    requestBody?: never;
    responses: {
      /** @description Successful Response */
      200: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["ExternalEvaluationResult"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  evaluate_rpc_api_platform_policies__policy_id__evaluations_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        policy_id: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ExternalEvaluationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["EvaluationSummary"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
  invoke_rpc_api_platform_workflow_triggers__uid__invoke_post: {
    parameters: {
      query?: never;
      header?: never;
      path: {
        uid: string;
      };
      cookie?: never;
    };
    requestBody: {
      content: {
        "application/json": components["schemas"]["ExternalEvaluationCommand"];
      };
    };
    responses: {
      /** @description Successful Response */
      202: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["EvaluationSummary"];
        };
      };
      /** @description Validation Error */
      422: {
        headers: {
          [name: string]: unknown;
        };
        content: {
          "application/json": components["schemas"]["HTTPValidationError"];
        };
      };
    };
  };
}
