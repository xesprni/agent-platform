-- 自动生成：全部项目表共用一个数据库；仅用于明确选定的全新空库。
-- 来源为当前 ORM，继承目标环境默认引擎、字符集和排序规则。

CREATE TABLE access_operation (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	operation_id BINARY(16) NOT NULL COMMENT '调用方防重操作UUID',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '真实操作者内部键',
	action VARCHAR(80) NOT NULL COMMENT '安全操作种类',
	request_digest VARCHAR(64) NOT NULL COMMENT '无秘密业务输入SHA256摘要',
	resource_id BINARY(16) NOT NULL COMMENT '已操作资源公开UUID',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_access_operation PRIMARY KEY (id),
	CONSTRAINT uq_access_operation_tenant_id UNIQUE (tenant_id, operation_id)
) COMMENT='安全操作防重回执';

CREATE INDEX ix_access_operation_actor_id ON access_operation (actor_id);

CREATE TABLE access_role (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '角色公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	code VARCHAR(80) NOT NULL COMMENT '租户内稳定角色代码',
	name VARCHAR(120) NOT NULL COMMENT '角色显示名称',
	description VARCHAR(1000) NOT NULL COMMENT '角色职责说明',
	kind VARCHAR(20) NOT NULL COMMENT '适用主体human/service',
	enabled BOOL NOT NULL COMMENT '是否参与当前授权',
	permission_ceiling JSON NOT NULL COMMENT '创建时固定的自定义角色能力上限',
	protected BOOL NOT NULL COMMENT '管理及模板角色受控维护',
	revision INTEGER NOT NULL COMMENT '乐观锁修订',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_access_role PRIMARY KEY (id),
	CONSTRAINT uq_access_role_tenant_id UNIQUE (tenant_id, code),
	CONSTRAINT uq_access_role_uid UNIQUE (uid)
) COMMENT='角色与不可变能力上限';

CREATE INDEX ix_access_role_tenant_id ON access_role (tenant_id);

CREATE TABLE access_role_permission (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	role_id BIGINT UNSIGNED NOT NULL COMMENT '角色内部键',
	permission_code VARCHAR(80) NOT NULL COMMENT '有限目录的能力代码',
	CONSTRAINT pk_access_role_permission PRIMARY KEY (id),
	CONSTRAINT uniq_access_role_permission UNIQUE (role_id, permission_code)
) COMMENT='角色有限能力成员';

CREATE TABLE agent_asset (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	kind VARCHAR(20) NOT NULL COMMENT '资源或执行类型',
	name VARCHAR(120) NOT NULL COMMENT '资源显示名称',
	description TEXT NOT NULL COMMENT '资源说明',
	revision INTEGER NOT NULL COMMENT '修订号',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	encrypted_credential TEXT COMMENT '受控凭据密文',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_asset PRIMARY KEY (id),
	CONSTRAINT uq_agent_asset_uid UNIQUE (uid)
) COMMENT='模型/MCP/Skill 资产';

CREATE INDEX ix_agent_asset_tenant_kind ON agent_asset (tenant_id, kind);

CREATE TABLE agent_asset_revision (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	asset_id BIGINT UNSIGNED NOT NULL COMMENT '资产内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	config JSON NOT NULL COMMENT '不含秘密的固定配置正文',
	digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_asset_revision PRIMARY KEY (id),
	CONSTRAINT uq_agent_asset_revision_asset_id UNIQUE (asset_id, revision)
) COMMENT='资产不可变修订';

CREATE TABLE agent_event (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	sequence INTEGER NOT NULL COMMENT '父运行内事件序号',
	type VARCHAR(40) NOT NULL COMMENT '事件类型',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_event PRIMARY KEY (id),
	CONSTRAINT uq_agent_event_run_id UNIQUE (run_id, sequence)
) COMMENT='持久 SSE 事件';

CREATE TABLE agent_message (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	thread_id BIGINT UNSIGNED NOT NULL COMMENT '会话内部键',
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	`role` VARCHAR(20) NOT NULL COMMENT '消息角色',
	content TEXT NOT NULL COMMENT '内容正文',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_message PRIMARY KEY (id),
	CONSTRAINT uq_agent_message_uid UNIQUE (uid)
) COMMENT='页面持久消息';

CREATE INDEX ix_agent_message_run_id ON agent_message (run_id);

CREATE INDEX ix_agent_message_thread_created ON agent_message (thread_id, created_at);

CREATE INDEX ix_agent_message_thread_id ON agent_message (thread_id, id);

CREATE TABLE agent_model_request_usage (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	call_index INTEGER NOT NULL COMMENT '运行内模型请求序号',
	reserved_tokens BIGINT NOT NULL COMMENT '本次预留令牌数',
	reported_input_tokens BIGINT COMMENT '供应商报告的输入令牌数',
	reported_output_tokens BIGINT COMMENT '供应商报告的输出令牌数',
	reported_total_tokens BIGINT COMMENT '供应商报告的总令牌数',
	settled BOOL NOT NULL COMMENT '用量预留是否已结算',
	outcome VARCHAR(16) NOT NULL COMMENT '观测结果状态',
	started_at DATETIME(6) NOT NULL COMMENT '开始时间；UTC',
	finished_at DATETIME(6) COMMENT '结束时间；UTC',
	CONSTRAINT pk_agent_model_request_usage PRIMARY KEY (id),
	CONSTRAINT uniq_agent_model_request_call UNIQUE (run_id, call_index)
) COMMENT='物理模型请求用量';

CREATE TABLE agent_profile (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	owner_id BIGINT UNSIGNED NOT NULL COMMENT '所有者内部键',
	visibility VARCHAR(16) NOT NULL COMMENT '资源可见范围' DEFAULT 'tenant',
	name VARCHAR(120) NOT NULL COMMENT '资源显示名称',
	description TEXT NOT NULL COMMENT '资源说明',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	revision INTEGER NOT NULL COMMENT '修订号',
	active_revision INTEGER COMMENT '当前生效修订号',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_profile PRIMARY KEY (id),
	CONSTRAINT uq_agent_profile_uid UNIQUE (uid)
) COMMENT='Agent 配置入口';

CREATE INDEX ix_agent_profile_owner_id ON agent_profile (owner_id);

CREATE INDEX ix_agent_profile_tenant_id ON agent_profile (tenant_id);

CREATE TABLE agent_profile_revision (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	profile_id BIGINT UNSIGNED NOT NULL COMMENT 'Agent配置内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	schema_version INTEGER NOT NULL COMMENT '正文格式版本号' DEFAULT '4',
	config JSON NOT NULL COMMENT '不含秘密的固定配置正文',
	digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	dependency_bindings JSON COMMENT '公开依赖标识及固定版本绑定',
	published BOOL NOT NULL COMMENT '该修订是否已发布',
	creator_id BIGINT UNSIGNED NOT NULL COMMENT '修订创建者内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_profile_revision PRIMARY KEY (id),
	CONSTRAINT uq_agent_profile_revision_profile_id UNIQUE (profile_id, revision)
) COMMENT='Agent 配置修订';

CREATE INDEX ix_agent_profile_revision_creator_id ON agent_profile_revision (creator_id);

CREATE TABLE agent_run (
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	thread_id BIGINT UNSIGNED NOT NULL COMMENT '会话内部键',
	request_key VARCHAR(120) NOT NULL COMMENT '请求幂等键',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	profile_revision INTEGER NOT NULL COMMENT '固定Agent修订号',
	resume_payload JSON COMMENT '恢复输入载荷',
	event_sequence INTEGER NOT NULL COMMENT '运行内事件序号',
	writer_stopped BOOL NOT NULL COMMENT '已确认旧写入者停止',
	model_calls INTEGER NOT NULL COMMENT '已预留模型调用次数' DEFAULT '0',
	tool_calls INTEGER NOT NULL COMMENT '已预留工具调用次数' DEFAULT '0',
	tokens_reserved INTEGER NOT NULL COMMENT '累计预留令牌数' DEFAULT '0',
	execution_seconds DECIMAL(18, 6) NOT NULL COMMENT '累计执行耗时；秒' DEFAULT '0.000000',
	tool_catalog JSON COMMENT '固定可调用工具目录',
	budget_deadline DATETIME(6) COMMENT '预算截止时间；UTC',
	worker_host VARCHAR(64) COMMENT '所属Worker主机',
	worker_pid INTEGER COMMENT '所属Worker进程号',
	worker_process_started_at DATETIME(6) COMMENT 'Worker进程创建时间；UTC',
	worker_attempt INTEGER COMMENT '当前Worker尝试序号',
	worker_registered_at DATETIME(6) COMMENT 'Worker身份登记时间；UTC',
	checkpoint_id VARCHAR(64) COMMENT '包含隔离代次的SDK线程键；不是检查点版本号',
	recovery_requested BOOL NOT NULL COMMENT '是否请求恢复' DEFAULT '0',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_run PRIMARY KEY (run_id),
	CONSTRAINT uq_agent_run_thread_id UNIQUE (thread_id, request_key)
) COMMENT='Agent 运行扩展';

CREATE INDEX ix_agent_run_thread_id ON agent_run (thread_id);

CREATE TABLE agent_thread (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	profile_id BIGINT UNSIGNED NOT NULL COMMENT 'Agent配置内部键',
	title VARCHAR(120) NOT NULL COMMENT '会话标题',
	creation_key_digest VARCHAR(64) COMMENT '会话创建幂等键摘要；旧调用为空',
	creation_input_digest VARCHAR(64) COMMENT '原始创建请求摘要；不包含动态发布指针',
	profile_revision INTEGER COMMENT '固定Agent修订号',
	policy_id BIGINT UNSIGNED COMMENT '策略内部键',
	policy_context JSON COMMENT '固定策略公开上下文',
	active_run_id BIGINT UNSIGNED COMMENT '当前占用运行内部键；由应用维护',
	checkpoint_generation INTEGER NOT NULL COMMENT '检查点隔离代次' DEFAULT '0',
	purge_state VARCHAR(16) NOT NULL COMMENT '清理状态' DEFAULT 'ACTIVE',
	purge_phase VARCHAR(16) COMMENT '清理阶段',
	purge_cursor BIGINT UNSIGNED COMMENT '内部清理续扫游标',
	purge_reason TEXT COMMENT '清理原因',
	purge_requested_at DATETIME(6) COMMENT '清理申请时间；UTC',
	purge_completed_at DATETIME(6) COMMENT '清理完成时间；UTC',
	purge_claim_token VARCHAR(36) COMMENT '清理领取隔离令牌',
	purge_lease_until DATETIME(6) COMMENT '清理租约截止时间；UTC',
	purge_error_code VARCHAR(64) COMMENT '清理错误码',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_thread PRIMARY KEY (id),
	CONSTRAINT uq_agent_thread_creation_key UNIQUE (tenant_id, actor_id, profile_id, creation_key_digest),
	CONSTRAINT uq_agent_thread_uid UNIQUE (uid)
) COMMENT='会话与清理状态';

CREATE INDEX ix_agent_thread_active_run ON agent_thread (active_run_id);

CREATE INDEX ix_agent_thread_actor_id ON agent_thread (actor_id);

CREATE INDEX ix_agent_thread_owner ON agent_thread (tenant_id, actor_id, created_at);

CREATE INDEX ix_agent_thread_policy_id ON agent_thread (policy_id);

CREATE INDEX ix_agent_thread_profile_id ON agent_thread (profile_id);

CREATE INDEX ix_agent_thread_purge_due ON agent_thread (purge_state, purge_lease_until);

CREATE TABLE agent_thread_purge_target (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	thread_id BIGINT UNSIGNED NOT NULL COMMENT '会话内部键',
	kind VARCHAR(16) NOT NULL COMMENT '资源或执行类型',
	target_key VARCHAR(64) NOT NULL COMMENT '冻结SDK清理目标标识',
	CONSTRAINT pk_agent_thread_purge_target PRIMARY KEY (id),
	CONSTRAINT uq_agent_thread_purge_target_thread_id UNIQUE (thread_id, kind, target_key)
) COMMENT='冻结清理目标';

CREATE TABLE agent_tool_receipt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	tool_call_id VARCHAR(160) NOT NULL COMMENT '运行内工具调用标识',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	result JSON NOT NULL COMMENT '固定结果正文',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_agent_tool_receipt PRIMARY KEY (id),
	CONSTRAINT uq_agent_tool_receipt_run_id UNIQUE (run_id, tool_call_id)
) COMMENT='工具幂等回执';

CREATE TABLE api_key (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '所属身份内部键',
	token_hash VARCHAR(64) NOT NULL COMMENT '服务密钥SHA256摘要',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_api_key PRIMARY KEY (id),
	CONSTRAINT uq_api_key_uid UNIQUE (uid),
	CONSTRAINT uq_api_key_token_hash UNIQUE (token_hash)
) COMMENT='服务凭据摘要';

CREATE INDEX ix_api_key_identity_id ON api_key (identity_id);

CREATE TABLE application (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '应用稳定公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	name VARCHAR(120) NOT NULL COMMENT '应用显示名称',
	description VARCHAR(1000) NOT NULL COMMENT '应用职责说明',
	service_identity_id BIGINT UNSIGNED NOT NULL COMMENT '独占service主体内部键',
	owner_identity_id BIGINT UNSIGNED NOT NULL COMMENT '人工负责人内部键',
	enabled BOOL NOT NULL COMMENT '是否允许当前请求与新外部动作',
	revision INTEGER NOT NULL COMMENT '管理CAS修订',
	authz_revision INTEGER NOT NULL COMMENT 'scope和资源授权修订；旧JWT失效',
	scopes JSON NOT NULL COMMENT '允许的有限scope集合',
	budgets JSON NOT NULL COMMENT '类型化跨进程预算',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	last_used_at DATETIME(6) COMMENT '最近调用时间；UTC',
	CONSTRAINT pk_application PRIMARY KEY (id),
	CONSTRAINT uq_application_uid UNIQUE (uid),
	CONSTRAINT uq_application_service_identity_id UNIQUE (service_identity_id)
) COMMENT='外部应用配置';

CREATE INDEX ix_application_owner_identity_id ON application (owner_identity_id);

CREATE INDEX ix_application_tenant_created ON application (tenant_id, created_at, id);

CREATE TABLE application_credential (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '凭据公开UUID',
	application_id BIGINT UNSIGNED NOT NULL COMMENT '所属应用内部键',
	api_key_id BIGINT UNSIGNED NOT NULL COMMENT '唯一秘密摘要所在ApiKey内部键',
	name VARCHAR(120) NOT NULL COMMENT '凭据用途名称',
	fingerprint VARCHAR(16) NOT NULL COMMENT '非秘密指纹用于核验',
	enabled BOOL NOT NULL COMMENT '凭据是否允许新的开放请求',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	expires_at DATETIME(6) COMMENT '当前凭据截止；空表示长期有效',
	legacy_expires_at DATETIME(6) COMMENT '简化前的到期时间，仅作历史保留',
	revoked_at DATETIME(6) COMMENT '撤销时间；UTC',
	last_used_at DATETIME(6) COMMENT '最近调用时间；UTC',
	CONSTRAINT pk_application_credential PRIMARY KEY (id),
	CONSTRAINT uq_application_credential_uid UNIQUE (uid),
	CONSTRAINT uq_application_credential_api_key_id UNIQUE (api_key_id)
) COMMENT='应用凭据元数据';

CREATE INDEX ix_application_credential_application ON application_credential (application_id, expires_at);

CREATE TABLE application_policy_grant (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	application_id BIGINT UNSIGNED NOT NULL COMMENT '应用内部键',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	can_execute BOOL NOT NULL COMMENT '是否可接受执行',
	can_read BOOL NOT NULL COMMENT '是否可读本应用运行',
	allowed_output_paths JSON NOT NULL COMMENT '有界JSON Pointer叶子路径',
	CONSTRAINT pk_application_policy_grant PRIMARY KEY (id),
	CONSTRAINT uniq_application_policy_grant UNIQUE (application_id, policy_id)
) COMMENT='具体策略及结果字段授权';

CREATE INDEX ix_application_policy_grant_policy_id ON application_policy_grant (policy_id);

CREATE TABLE application_rate_bucket (
	`key` VARCHAR(200) NOT NULL COMMENT '固定global/tenant/application用途键',
	tokens DECIMAL(18, 12) NOT NULL COMMENT '剩余令牌，按受控容量封顶',
	updated_at DATETIME(6) NOT NULL COMMENT '最近补充时间；UTC',
	CONSTRAINT pk_application_rate_bucket PRIMARY KEY (`key`)
) COMMENT='跨实例持久令牌桶';

CREATE TABLE audit_record (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED COMMENT '操作者内部键',
	category VARCHAR(20) NOT NULL COMMENT 'business/security事件类别' DEFAULT 'business',
	outcome VARCHAR(20) NOT NULL COMMENT 'success/failure/rejected事件结果' DEFAULT 'success',
	trace_id VARCHAR(64) COMMENT '脱敏请求追踪标识',
	application_id BINARY(16) COMMENT '外部应用公开UUID；匿名事件可空',
	action VARCHAR(80) NOT NULL COMMENT '操作类型',
	resource_id VARCHAR(64) NOT NULL COMMENT '多态资源公开标识',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_audit_record PRIMARY KEY (id),
	CONSTRAINT uq_audit_record_uid UNIQUE (uid)
) COMMENT='业务与安全审计';

CREATE INDEX ix_audit_category_resource_time ON audit_record (tenant_id, category, resource_id, created_at, id);

CREATE INDEX ix_audit_category_time ON audit_record (tenant_id, category, created_at, id);

CREATE INDEX ix_audit_record_actor_id ON audit_record (actor_id);

CREATE INDEX ix_audit_record_resource_id ON audit_record (resource_id);

CREATE INDEX ix_audit_tenant_time ON audit_record (tenant_id, created_at);

CREATE TABLE auth_session (
	credential_epoch INTEGER NOT NULL COMMENT '接受时凭据版本',
	auth_time DATETIME(6) NOT NULL COMMENT '最近实际认证时间UTC',
	auth_methods JSON NOT NULL COMMENT '实际完成的认证方式',
	created_at DATETIME(6) NOT NULL COMMENT '首次登录UTC',
	last_seen_at DATETIME(6) NOT NULL COMMENT '最近活动UTC，不延长期限',
	expires_at DATETIME(6) NOT NULL COMMENT '固定绝对截止UTC',
	revoked_at DATETIME(6) COMMENT '撤销时间UTC',
	user_agent VARCHAR(256) COMMENT '有界客户端描述',
	ip VARCHAR(64) COMMENT '直连来源，不信任任意转发头',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '所属身份内部键',
	CONSTRAINT pk_auth_session PRIMARY KEY (id),
	CONSTRAINT uq_auth_session_uid UNIQUE (uid)
) COMMENT='人工持久会话';

CREATE INDEX ix_auth_session_identity_id ON auth_session (identity_id);

CREATE INDEX ix_auth_session_owner_expiry ON auth_session (tenant_id, identity_id, expires_at);

CREATE TABLE auth_throttle (
	bucket_hash VARCHAR(64) NOT NULL COMMENT '入口和主体摘要',
	window_start DATETIME(6) NOT NULL COMMENT '当前窗口起点UTC',
	attempts INTEGER NOT NULL COMMENT '当前窗口已预留次数',
	CONSTRAINT pk_auth_throttle PRIMARY KEY (bucket_hash)
) COMMENT='共享认证窗口预算';

CREATE INDEX ix_auth_throttle_window_start ON auth_throttle (window_start);

CREATE TABLE bot_a2a_message (
	source_chat_id BIGINT UNSIGNED NOT NULL COMMENT '发起会话',
	target_chat_id BIGINT UNSIGNED NOT NULL COMMENT '目标会话',
	chain_id BIGINT UNSIGNED NOT NULL COMMENT '调用链',
	parent_id BIGINT UNSIGNED COMMENT '被答复的原消息',
	request_key VARCHAR(64) NOT NULL COMMENT '消息幂等摘要',
	path JSON NOT NULL COMMENT '调用路径',
	hop_depth INTEGER NOT NULL COMMENT '调用深度',
	kind VARCHAR(20) NOT NULL COMMENT '通信类型',
	content TEXT NOT NULL COMMENT '协作正文',
	failures INTEGER NOT NULL COMMENT '回报连续失败次数',
	retry_at DATETIME(6) COMMENT '回报下次尝试时间 UTC',
	pending BOOL NOT NULL COMMENT '等待回报',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_a2a_message PRIMARY KEY (id),
	CONSTRAINT uq_bot_a2a_message_source_chat_id UNIQUE (source_chat_id, request_key),
	CONSTRAINT uq_bot_a2a_message_parent_id UNIQUE (parent_id),
	CONSTRAINT uq_bot_a2a_message_uid UNIQUE (uid)
) COMMENT='协作消息';

CREATE INDEX ix_bot_a2a_message_chain_id ON bot_a2a_message (chain_id);

CREATE INDEX ix_bot_a2a_message_target_chat_id ON bot_a2a_message (target_chat_id);

CREATE INDEX ix_bot_pending ON bot_a2a_message (pending, id);

CREATE TABLE bot_chain (
	used INTEGER NOT NULL COMMENT '已分配消息数',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_chain PRIMARY KEY (id),
	CONSTRAINT uq_bot_chain_uid UNIQUE (uid)
) COMMENT='协作链';

CREATE TABLE bot_chat (
	scope_key VARCHAR(64) NOT NULL COMMENT '主页键或会话作用域摘要',
	title VARCHAR(120) NOT NULL COMMENT '标题',
	application_id BIGINT UNSIGNED COMMENT '外部应用',
	session_key VARCHAR(120) COMMENT '协议会话标识',
	input_digest VARCHAR(64) COMMENT '外部任务原始请求摘要',
	thread_id BIGINT UNSIGNED COMMENT '当前引擎会话',
	last_run_id BIGINT UNSIGNED COMMENT '最近运行',
	bot_id BIGINT UNSIGNED NOT NULL COMMENT '所属角色',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_chat PRIMARY KEY (id),
	CONSTRAINT uq_bot_chat_bot_id UNIQUE (bot_id, scope_key),
	CONSTRAINT uq_bot_chat_uid UNIQUE (uid)
) COMMENT='角色会话';

CREATE INDEX ix_bot_chat_application_id ON bot_chat (application_id);

CREATE INDEX ix_bot_chat_last_run_id ON bot_chat (last_run_id);

CREATE INDEX ix_bot_chat_thread_id ON bot_chat (thread_id);

CREATE TABLE bot_item (
	chat_id BIGINT UNSIGNED NOT NULL COMMENT '所属会话',
	title VARCHAR(120) NOT NULL COMMENT '任务',
	done_means TEXT NOT NULL COMMENT '完成标准',
	state VARCHAR(20) NOT NULL COMMENT '当前状态',
	revision INTEGER NOT NULL COMMENT '状态修订',
	question TEXT NOT NULL COMMENT '待确认问题',
	context TEXT NOT NULL COMMENT '决策背景',
	choices JSON NOT NULL COMMENT '快捷答案',
	run_id BIGINT UNSIGNED COMMENT '绑定的当前运行',
	attempt INTEGER COMMENT '等待中的运行批次',
	bot_id BIGINT UNSIGNED NOT NULL COMMENT '所属角色',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_item PRIMARY KEY (id),
	CONSTRAINT uq_bot_item_uid UNIQUE (uid)
) COMMENT='任务项';

CREATE INDEX ix_bot_item_chat_id ON bot_item (chat_id);

CREATE INDEX ix_bot_item_run_id ON bot_item (run_id);

CREATE INDEX ix_bot_item_state ON bot_item (bot_id, state);

CREATE INDEX ix_bot_item_state_id ON bot_item (state, id);

CREATE TABLE bot_item_event (
	item_id BIGINT UNSIGNED NOT NULL COMMENT '任务',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '执行身份',
	state VARCHAR(20) NOT NULL COMMENT '事件状态',
	note TEXT NOT NULL COMMENT '备注或决策',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_item_event PRIMARY KEY (id),
	CONSTRAINT uq_bot_item_event_uid UNIQUE (uid)
) COMMENT='任务时间线';

CREATE INDEX ix_bot_item_event_actor_id ON bot_item_event (actor_id);

CREATE INDEX ix_bot_item_event_item_id ON bot_item_event (item_id);

CREATE TABLE bot_memory (
	topic VARCHAR(60) NOT NULL COMMENT '主题',
	content TEXT NOT NULL COMMENT '事实',
	source VARCHAR(120) NOT NULL COMMENT '来源',
	active BOOL NOT NULL COMMENT '有效',
	revision INTEGER NOT NULL COMMENT '编辑修订',
	bot_id BIGINT UNSIGNED NOT NULL COMMENT '所属角色',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_memory PRIMARY KEY (id),
	CONSTRAINT uq_bot_memory_uid UNIQUE (uid)
) COMMENT='角色记忆';

CREATE INDEX ix_bot_memory_bot_id ON bot_memory (bot_id);

CREATE TABLE bot_profile (
	owner_id BIGINT UNSIGNED NOT NULL COMMENT '拥有者',
	profile_id BIGINT UNSIGNED NOT NULL COMMENT '已发布智能体',
	agent_revision INTEGER NOT NULL COMMENT '固定发布修订',
	revision INTEGER NOT NULL COMMENT '配置修订',
	name VARCHAR(80) NOT NULL COMMENT '名称',
	description TEXT NOT NULL COMMENT '职责',
	soul_prompt TEXT NOT NULL COMMENT '角色指令',
	avatar VARCHAR(12) NOT NULL COMMENT '头像',
	color VARCHAR(20) NOT NULL COMMENT '标识颜色',
	enabled BOOL NOT NULL COMMENT '启用',
	archived BOOL NOT NULL COMMENT '已归档',
	partners JSON NOT NULL COMMENT '允许协作的角色编号',
	external BOOL NOT NULL COMMENT '开放接入',
	applications JSON NOT NULL COMMENT '允许接入的应用编号',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_profile PRIMARY KEY (id),
	CONSTRAINT uq_bot_profile_uid UNIQUE (uid)
) COMMENT='角色配置';

CREATE INDEX ix_bot_owner ON bot_profile (owner_id, tenant_id, archived);

CREATE INDEX ix_bot_profile_profile_id ON bot_profile (profile_id);

CREATE TABLE bot_turn (
	chat_id BIGINT UNSIGNED NOT NULL COMMENT '会话',
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行',
	chain_id BIGINT UNSIGNED NOT NULL COMMENT '调用链',
	path JSON NOT NULL COMMENT '有向角色路径',
	request_key VARCHAR(64) NOT NULL COMMENT '本轮请求摘要',
	input_digest VARCHAR(64) NOT NULL COMMENT '内容摘要',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_bot_turn PRIMARY KEY (id),
	CONSTRAINT uq_bot_turn_chat_id UNIQUE (chat_id, request_key),
	CONSTRAINT uq_bot_turn_run_id UNIQUE (run_id),
	CONSTRAINT uq_bot_turn_uid UNIQUE (uid)
) COMMENT='角色运行关联';

CREATE INDEX ix_bot_turn_chain_id ON bot_turn (chain_id);

CREATE INDEX ix_bot_turn_chat_id_id ON bot_turn (chat_id, id);

CREATE TABLE connection_revision (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	connection_id BIGINT UNSIGNED NOT NULL COMMENT '连接内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	config JSON NOT NULL COMMENT '不含秘密的固定配置正文',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_connection_revision PRIMARY KEY (id),
	CONSTRAINT uq_connection_revision_connection_id UNIQUE (connection_id, revision)
) COMMENT='公开连接修订';

CREATE INDEX ix_connection_revision_tenant_id ON connection_revision (tenant_id);

CREATE TABLE data_connection (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	name VARCHAR(160) NOT NULL COMMENT '资源显示名称',
	kind VARCHAR(16) NOT NULL COMMENT '资源或执行类型',
	active_revision INTEGER NOT NULL COMMENT '当前生效修订号',
	credential_generation INTEGER NOT NULL COMMENT '凭据轮换代次',
	credential_ciphertext TEXT COMMENT '受控凭据密文',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	credential_revisions JSON COMMENT '当前凭据已验证的修订号；空值表示历史未记录',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_data_connection PRIMARY KEY (id),
	CONSTRAINT uq_data_connection_tenant_id UNIQUE (tenant_id, name),
	CONSTRAINT uq_data_connection_uid UNIQUE (uid)
) COMMENT='连接资源与秘密';

CREATE INDEX ix_data_connection_tenant_id ON data_connection (tenant_id);

CREATE TABLE database_execution_receipt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	tool_call_id VARCHAR(160) NOT NULL COMMENT '运行内工具调用标识',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	effect_digest VARCHAR(64) NOT NULL COMMENT '外部副作用摘要',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	attempt_token VARCHAR(64) NOT NULL COMMENT '当前尝试隔离令牌',
	connection_id BIGINT UNSIGNED NOT NULL COMMENT '连接内部键',
	connection_revision INTEGER NOT NULL COMMENT '固定连接修订号',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	result JSON COMMENT '固定结果正文',
	error_code VARCHAR(64) COMMENT '机器错误码',
	source_error_code INTEGER COMMENT '外部来源错误码',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	observed_at DATETIME(6) COMMENT '事实观测时间；UTC',
	CONSTRAINT pk_database_execution_receipt PRIMARY KEY (id),
	CONSTRAINT uq_database_execution_receipt_tenant_id UNIQUE (tenant_id, run_id, tool_call_id),
	CONSTRAINT uq_database_execution_receipt_uid UNIQUE (uid)
) COMMENT='外部数据库命令回执';

CREATE INDEX ix_database_execution_effect ON database_execution_receipt (tenant_id, run_id, effect_digest, status);

CREATE INDEX ix_database_execution_receipt_actor_id ON database_execution_receipt (actor_id);

CREATE INDEX ix_database_execution_receipt_connection_id ON database_execution_receipt (connection_id);

CREATE INDEX ix_database_execution_receipt_run_id ON database_execution_receipt (run_id);

CREATE TABLE delivery_destination (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID' DEFAULT (UUID_TO_BIN(UUID())),
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	name VARCHAR(160) NOT NULL COMMENT '目标名称',
	description VARCHAR(2000) NOT NULL COMMENT '目标说明' DEFAULT '',
	kind VARCHAR(16) NOT NULL COMMENT '投递协议类型',
	enabled BOOL NOT NULL COMMENT '是否允许新运行投递' DEFAULT 1,
	revision INTEGER NOT NULL COMMENT '并发控制修订' DEFAULT 1,
	active_version INTEGER NOT NULL COMMENT '当前配置版本' DEFAULT 1,
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC' DEFAULT NULL,
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC' DEFAULT CURRENT_TIMESTAMP(6),
	updated_at DATETIME(6) NOT NULL COMMENT '修改时间；UTC' DEFAULT CURRENT_TIMESTAMP(6),
	CONSTRAINT pk_delivery_destination PRIMARY KEY (id),
	CONSTRAINT uniq_delivery_destination_tenant_name UNIQUE (tenant_id, name),
	CONSTRAINT uniq_delivery_destination_uid UNIQUE (uid)
) COMMENT='独立投递目标';

CREATE INDEX idx_delivery_destination_directory ON delivery_destination (tenant_id, kind, enabled, id);

CREATE TABLE delivery_destination_version (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	destination_id BIGINT UNSIGNED NOT NULL COMMENT '投递目标内部键',
	version INTEGER NOT NULL COMMENT '配置版本',
	connection_id BIGINT UNSIGNED NOT NULL COMMENT '专属加密连接内部键',
	config JSON COMMENT '公开协议配置；不含认证正文',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC' DEFAULT CURRENT_TIMESTAMP(6),
	CONSTRAINT pk_delivery_destination_version PRIMARY KEY (id),
	CONSTRAINT uniq_delivery_destination_version_destination UNIQUE (destination_id, version)
) COMMENT='投递目标不可变配置版本';

CREATE INDEX idx_delivery_destination_version_connection ON delivery_destination_version (tenant_id, connection_id);

CREATE INDEX idx_delivery_destination_version_connection_id ON delivery_destination_version (connection_id);

CREATE TABLE doris_grant (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	connection_id BIGINT UNSIGNED NOT NULL COMMENT '连接内部键',
	database_name VARCHAR(64) NOT NULL COMMENT '外部数据库名称',
	tables JSON NOT NULL COMMENT '授权表集合',
	source_isolation VARCHAR(30) NOT NULL COMMENT '来源隔离模式',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	CONSTRAINT pk_doris_grant PRIMARY KEY (id),
	CONSTRAINT uq_doris_grant_tenant_id UNIQUE (tenant_id, connection_id, database_name)
) COMMENT='旧 Doris 实时授权';

CREATE INDEX ix_doris_grant_connection_id ON doris_grant (connection_id);

CREATE INDEX ix_doris_grant_tenant_id ON doris_grant (tenant_id);

CREATE TABLE external_a2a_agent (
	name VARCHAR(80) NOT NULL COMMENT '远端名称',
	card_url TEXT NOT NULL COMMENT '卡片地址',
	endpoint TEXT NOT NULL COMMENT '固定同源端点',
	encrypted_token TEXT NOT NULL COMMENT '加密凭据',
	enabled BOOL NOT NULL COMMENT '可调用',
	bot_id BIGINT UNSIGNED NOT NULL COMMENT '所属角色',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开编号',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	created_at DATETIME(6) NOT NULL COMMENT '记录时间 UTC',
	CONSTRAINT pk_external_a2a_agent PRIMARY KEY (id),
	CONSTRAINT uq_external_a2a_agent_uid UNIQUE (uid)
) COMMENT='远端角色';

CREATE INDEX ix_external_a2a_agent_bot_id ON external_a2a_agent (bot_id);

CREATE TABLE factor_recovery_code (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	factor_id BIGINT UNSIGNED NOT NULL COMMENT '所属因子内部键',
	code_hash VARCHAR(64) NOT NULL COMMENT '随机恢复码SHA256摘要',
	consumed_at DATETIME(6) COMMENT '消费UTC',
	CONSTRAINT pk_factor_recovery_code PRIMARY KEY (id),
	CONSTRAINT uq_factor_recovery_code_code_hash UNIQUE (code_hash)
) COMMENT='单次MFA恢复码';

CREATE INDEX ix_factor_recovery_code_factor_id ON factor_recovery_code (factor_id);

CREATE TABLE history_analysis_report (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	request_key VARCHAR(120) NOT NULL COMMENT '请求幂等键',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	parent_run_id BIGINT UNSIGNED COMMENT '父运行内部键',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	candidate_change_id BIGINT UNSIGNED COMMENT '候选内部键；由应用维护',
	candidate_revision INTEGER COMMENT '候选固定修订号',
	candidate_digest VARCHAR(64) COMMENT '候选固定内容摘要',
	report_digest VARCHAR(64) NOT NULL COMMENT '固定报告摘要',
	statistics JSON NOT NULL COMMENT '固定脱敏统计',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_history_analysis_report PRIMARY KEY (id),
	CONSTRAINT uq_history_analysis_report_tenant_id UNIQUE (tenant_id, actor_id, request_key),
	CONSTRAINT uq_history_analysis_report_uid UNIQUE (uid)
) COMMENT='历史分析报告';

CREATE INDEX ix_history_analysis_report_actor_id ON history_analysis_report (actor_id);

CREATE INDEX ix_history_analysis_report_candidate_change_id ON history_analysis_report (candidate_change_id);

CREATE INDEX ix_history_analysis_report_parent_run_id ON history_analysis_report (parent_run_id);

CREATE INDEX ix_history_analysis_report_policy_id ON history_analysis_report (policy_id);

CREATE INDEX ix_history_report_parent ON history_analysis_report (tenant_id, parent_run_id, created_at, id);

CREATE TABLE identity (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	username VARCHAR(120) NOT NULL COMMENT '租户内用户名',
	display_name VARCHAR(120) NOT NULL COMMENT '账号显示名称' DEFAULT '',
	revision INTEGER NOT NULL COMMENT '管理状态乐观锁修订' DEFAULT '1',
	is_admin BOOL NOT NULL COMMENT '人工账号是否为管理员' DEFAULT '0',
	credential_epoch INTEGER NOT NULL COMMENT '凭据撤销代数' DEFAULT '1',
	credential_state VARCHAR(20) NOT NULL COMMENT 'READY/INVITED/RESET_REQUIRED' DEFAULT 'READY',
	authz_mode VARCHAR(20) NOT NULL COMMENT '人工simple；服务legacy/roles；唯一权限来源' DEFAULT 'legacy',
	service_purpose VARCHAR(20) COMMENT 'internal/application；人工为空',
	locked_until DATETIME(6) COMMENT '临时认证锁定截止；UTC',
	auth_failure_window_start DATETIME(6) COMMENT '密码及第二因素合并失败窗口起点UTC',
	auth_failure_count INTEGER NOT NULL COMMENT '五分钟窗口内认证失败次数' DEFAULT '0',
	last_login_at DATETIME(6) COMMENT '最近完成登录时间；UTC',
	kind VARCHAR(20) NOT NULL COMMENT '资源或执行类型',
	password_hash VARCHAR(255) COMMENT 'Argon2密码摘要',
	permissions JSON NOT NULL COMMENT '实时权限集合',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	theme_preferences JSON COMMENT '本人管理台主题偏好，空值使用默认主题',
	theme_revision INTEGER NOT NULL COMMENT '主题偏好独立修订号' DEFAULT '0',
	CONSTRAINT pk_identity PRIMARY KEY (id),
	CONSTRAINT uq_identity_tenant_id UNIQUE (tenant_id, username),
	CONSTRAINT uq_identity_uid UNIQUE (uid)
) COMMENT='用户与服务身份';

CREATE INDEX ix_identity_tenant_id ON identity (tenant_id);

CREATE TABLE identity_challenge (
	purpose VARCHAR(32) NOT NULL COMMENT '封闭的挑战用途',
	token_hash VARCHAR(64) NOT NULL COMMENT '随机挑战SHA256摘要',
	credential_epoch INTEGER NOT NULL COMMENT '签发时凭据版本',
	expires_at DATETIME(6) NOT NULL COMMENT '截止UTC',
	remaining_attempts INTEGER NOT NULL COMMENT '剩余验证次数',
	consumed_at DATETIME(6) COMMENT '消费或废止UTC',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '所属身份内部键',
	CONSTRAINT pk_identity_challenge PRIMARY KEY (id),
	CONSTRAINT uq_identity_challenge_token_hash UNIQUE (token_hash),
	CONSTRAINT uq_identity_challenge_uid UNIQUE (uid)
) COMMENT='限定用途身份挑战';

CREATE INDEX ix_identity_challenge_expiry ON identity_challenge (expires_at);

CREATE INDEX ix_identity_challenge_identity_id ON identity_challenge (identity_id);

CREATE TABLE identity_role (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '主体内部键',
	role_id BIGINT UNSIGNED NOT NULL COMMENT '角色内部键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	CONSTRAINT pk_identity_role PRIMARY KEY (id),
	CONSTRAINT uniq_identity_role UNIQUE (identity_id, role_id)
) COMMENT='同租户身份角色绑定';

CREATE INDEX ix_identity_role_role_id ON identity_role (role_id);

CREATE INDEX ix_identity_role_tenant_id ON identity_role (tenant_id);

CREATE TABLE kafka_inbox (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	source_id VARCHAR(80) NOT NULL COMMENT '跨入口公开来源标识',
	subscription_id BIGINT UNSIGNED COMMENT 'Topic订阅内部键',
	routing_mode VARCHAR(16) NOT NULL COMMENT '消息路由模式' DEFAULT 'LEGACY',
	topic VARCHAR(200) NOT NULL COMMENT '外部Topic名称；区分大小写',
	`partition` INTEGER NOT NULL COMMENT '消息分区编号',
	offset BIGINT NOT NULL COMMENT '消息分区内偏移量',
	payload_digest VARCHAR(64) NOT NULL COMMENT '载荷内容摘要',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	run_id BIGINT UNSIGNED COMMENT '运行内部键',
	error_code VARCHAR(80) COMMENT '机器错误码',
	record_digest VARCHAR(64) COMMENT '物理消息内容摘要',
	raw_value LONGBLOB COMMENT '原始消息值字节',
	raw_key LONGBLOB COMMENT '原始消息键字节',
	raw_headers JSON COMMENT '原始消息头',
	value_is_null BOOL COMMENT '原始消息值是否为墓碑',
	payload_size BIGINT COMMENT '消息原文大小；字节',
	metadata_size BIGINT COMMENT '消息元数据大小；字节',
	storage_status VARCHAR(20) NOT NULL COMMENT '原文持久化状态' DEFAULT 'UNAVAILABLE',
	broker_timestamp BIGINT COMMENT '消息代理时间；UTC',
	scenario VARCHAR(120) COMMENT '业务场景标识',
	policy_id BIGINT UNSIGNED COMMENT '策略内部键',
	allowed_scenarios JSON COMMENT '允许的策略场景集合',
	message_max_bytes INTEGER COMMENT '消息正文大小上限；字节',
	submit_attempts INTEGER NOT NULL COMMENT '提交尝试次数' DEFAULT '0',
	next_attempt_at DATETIME(6) COMMENT '下次尝试时间；UTC',
	updated_at DATETIME(6) COMMENT '更新时间；UTC',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_inbox PRIMARY KEY (id),
	CONSTRAINT uq_kafka_inbox_tenant_id UNIQUE (tenant_id, source_id, topic, `partition`, offset),
	CONSTRAINT uq_kafka_inbox_uid UNIQUE (uid)
) COMMENT='物理消息原文台账';

CREATE INDEX ix_kafka_inbox_actor_id ON kafka_inbox (actor_id);

CREATE INDEX ix_kafka_inbox_run ON kafka_inbox (run_id);

CREATE INDEX ix_kafka_inbox_subscription_id ON kafka_inbox (subscription_id);

CREATE INDEX ix_kafka_inbox_tenant_policy ON kafka_inbox (tenant_id, policy_id, created_at, id);

CREATE INDEX ix_kafka_inbox_tenant_state ON kafka_inbox (tenant_id, status, created_at, id);

CREATE TABLE kafka_message_attempt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	message_id BIGINT UNSIGNED NOT NULL COMMENT '物理消息内部键',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	error_code VARCHAR(80) COMMENT '机器错误码',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_message_attempt PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_attempt_message_id UNIQUE (message_id, attempt),
	CONSTRAINT uq_kafka_message_attempt_uid UNIQUE (uid)
) COMMENT='单策略记录接受尝试';

CREATE INDEX ix_kafka_message_attempt_actor_id ON kafka_message_attempt (actor_id);

CREATE TABLE kafka_message_operation (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	message_id BIGINT UNSIGNED NOT NULL COMMENT '物理消息内部键',
	route_id BIGINT UNSIGNED COMMENT '消息策略分支内部键',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	idempotency_key VARCHAR(120) NOT NULL COMMENT '请求幂等键',
	command_digest VARCHAR(64) NOT NULL COMMENT '命令摘要',
	action VARCHAR(20) NOT NULL COMMENT '操作类型',
	status VARCHAR(20) NOT NULL COMMENT '业务状态',
	run_id BIGINT UNSIGNED COMMENT '运行内部键',
	source_run_id BIGINT UNSIGNED COMMENT '来源运行内部键',
	version_mode VARCHAR(20) COMMENT '版本选择模式',
	error_code VARCHAR(80) COMMENT '机器错误码',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_message_operation PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_operation_message_id UNIQUE (message_id, actor_id, idempotency_key),
	CONSTRAINT uq_kafka_message_operation_uid UNIQUE (uid)
) COMMENT='人工恢复与运行关联';

CREATE INDEX ix_kafka_message_operation_actor_id ON kafka_message_operation (actor_id);

CREATE INDEX ix_kafka_message_operation_message ON kafka_message_operation (message_id, created_at, id);

CREATE INDEX ix_kafka_message_operation_route_id ON kafka_message_operation (route_id);

CREATE INDEX ix_kafka_message_operation_run ON kafka_message_operation (run_id);

CREATE INDEX ix_kafka_message_operation_source_run_id ON kafka_message_operation (source_run_id);

CREATE TABLE kafka_message_route (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	message_id BIGINT UNSIGNED NOT NULL COMMENT '物理消息内部键',
	trigger_id BIGINT UNSIGNED NOT NULL COMMENT '消息触发器内部键',
	trigger_name VARCHAR(160) NOT NULL COMMENT '固定触发器名称',
	trigger_revision INTEGER NOT NULL COMMENT '固定触发器修订号',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	scenario VARCHAR(120) NOT NULL COMMENT '业务场景标识',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	run_id BIGINT UNSIGNED COMMENT '运行内部键',
	error_code VARCHAR(80) COMMENT '机器错误码',
	submit_attempts INTEGER NOT NULL COMMENT '提交尝试次数',
	next_attempt_at DATETIME(6) COMMENT '下次尝试时间；UTC',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间；UTC',
	CONSTRAINT pk_kafka_message_route PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_route UNIQUE (message_id, trigger_id),
	CONSTRAINT uq_kafka_message_route_uid UNIQUE (uid)
) COMMENT='逐策略处理分支';

CREATE INDEX ix_kafka_message_route_actor_id ON kafka_message_route (actor_id);

CREATE INDEX ix_kafka_message_route_policy_id ON kafka_message_route (policy_id);

CREATE INDEX ix_kafka_message_route_run_id ON kafka_message_route (run_id);

CREATE INDEX ix_kafka_message_route_trigger_id ON kafka_message_route (trigger_id);

CREATE INDEX ix_kafka_route_due ON kafka_message_route (status, next_attempt_at, id);

CREATE INDEX ix_kafka_route_policy ON kafka_message_route (tenant_id, policy_id, status, created_at);

CREATE INDEX ix_kafka_route_run ON kafka_message_route (tenant_id, run_id);

CREATE INDEX ix_kafka_route_trigger ON kafka_message_route (tenant_id, trigger_id, message_id);

CREATE TABLE kafka_outbox (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	destination_id VARCHAR(64) NOT NULL COMMENT '输出目标公开标识',
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	event_id VARCHAR(80) NOT NULL COMMENT '稳定外部事件标识',
	topic VARCHAR(200) NOT NULL COMMENT '外部Topic名称；区分大小写',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	status VARCHAR(20) NOT NULL COMMENT '业务状态',
	token VARCHAR(64) COMMENT '尝试隔离令牌',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	lease_until DATETIME(6) COMMENT '当前租约截止时间；UTC',
	sent_at DATETIME(6) COMMENT '外部发送确认时间；UTC',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_outbox PRIMARY KEY (id),
	CONSTRAINT uq_kafka_outbox_tenant_id UNIQUE (tenant_id, destination_id, run_id)
) COMMENT='Kafka outbox 结果输出';

CREATE INDEX ix_kafka_outbox_delivery ON kafka_outbox (destination_id, status, lease_until);

CREATE INDEX ix_kafka_outbox_run_id ON kafka_outbox (run_id);

CREATE TABLE kafka_route_attempt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	message_id BIGINT UNSIGNED NOT NULL COMMENT '物理消息内部键',
	route_id BIGINT UNSIGNED NOT NULL COMMENT '消息策略分支内部键',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	error_code VARCHAR(80) COMMENT '机器错误码',
	input_evidence JSON COMMENT '固定输入版本与安全字段诊断；旧记录为空',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_route_attempt PRIMARY KEY (id),
	CONSTRAINT uq_kafka_route_attempt UNIQUE (route_id, attempt),
	CONSTRAINT uq_kafka_route_attempt_uid UNIQUE (uid)
) COMMENT='分支接受尝试';

CREATE INDEX ix_kafka_route_attempt_actor_id ON kafka_route_attempt (actor_id);

CREATE INDEX ix_kafka_route_attempt_message_id ON kafka_route_attempt (message_id);

CREATE TABLE kafka_topic_subscription (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	connection_id BIGINT UNSIGNED NOT NULL COMMENT '连接内部键',
	connection_revision INTEGER NOT NULL COMMENT '固定连接修订号',
	topic VARCHAR(200) NOT NULL COMMENT '外部Topic名称；区分大小写',
	source_id VARCHAR(80) NOT NULL COMMENT '跨入口公开来源标识',
	consumer_group VARCHAR(200) NOT NULL COMMENT '外部消费者组标识',
	initial_position VARCHAR(16) NOT NULL COMMENT '首次消费起点模式',
	partition_offsets JSON NOT NULL COMMENT '固定分区消费起点集合',
	service_identity_id BIGINT UNSIGNED NOT NULL COMMENT '后台服务身份内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_topic_subscription PRIMARY KEY (id),
	CONSTRAINT uq_kafka_subscription_source UNIQUE (tenant_id, connection_id, topic),
	CONSTRAINT uq_kafka_topic_subscription_uid UNIQUE (uid),
	CONSTRAINT uq_kafka_topic_subscription_source_id UNIQUE (source_id),
	CONSTRAINT uq_kafka_topic_subscription_consumer_group UNIQUE (consumer_group)
) COMMENT='稳定 Topic 订阅';

CREATE INDEX ix_kafka_subscription_tenant ON kafka_topic_subscription (tenant_id, id);

CREATE INDEX ix_kafka_topic_subscription_connection_id ON kafka_topic_subscription (connection_id);

CREATE INDEX ix_kafka_topic_subscription_service_identity_id ON kafka_topic_subscription (service_identity_id);

CREATE TABLE kafka_trigger (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	name VARCHAR(160) NOT NULL COMMENT '资源显示名称',
	message_schema JSON COMMENT '消息正文Schema；缺省保留标准协议',
	routing_rule JSON COMMENT '消息字段路由条件；空值匹配全部' DEFAULT NULL,
	subscription_id BIGINT UNSIGNED NOT NULL COMMENT 'Topic订阅内部键',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	revision INTEGER NOT NULL COMMENT '修订号',
	service_identity_id BIGINT UNSIGNED NOT NULL COMMENT '后台服务身份内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_trigger PRIMARY KEY (id),
	CONSTRAINT uq_kafka_trigger_policy UNIQUE (subscription_id, policy_id),
	CONSTRAINT uq_kafka_trigger_uid UNIQUE (uid)
) COMMENT='逐策略触发器';

CREATE INDEX ix_kafka_trigger_policy_id ON kafka_trigger (policy_id);

CREATE INDEX ix_kafka_trigger_service_identity_id ON kafka_trigger (service_identity_id);

CREATE INDEX ix_kafka_trigger_subscription ON kafka_trigger (subscription_id, enabled, id);

CREATE INDEX ix_kafka_trigger_tenant ON kafka_trigger (tenant_id, created_at, id);

CREATE TABLE kafka_trigger_revision (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	trigger_id BIGINT UNSIGNED NOT NULL COMMENT '消息触发器内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	definition JSON NOT NULL COMMENT '触发器公开配置快照',
	content_digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_kafka_trigger_revision PRIMARY KEY (id),
	CONSTRAINT uq_kafka_trigger_revision UNIQUE (trigger_id, revision)
) COMMENT='触发器历史';

CREATE TABLE mfa_enrollment (
	session_id BIGINT UNSIGNED NOT NULL COMMENT '发起会话内部键',
	encrypted_secret TEXT NOT NULL COMMENT '受控加密待确认秘密',
	credential_epoch INTEGER NOT NULL COMMENT '发起时凭据版本',
	expires_at DATETIME(6) NOT NULL COMMENT '绑定截止UTC',
	remaining_attempts INTEGER NOT NULL COMMENT '剩余确认次数',
	consumed_at DATETIME(6) COMMENT '确认或废止UTC',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '所属身份内部键',
	CONSTRAINT pk_mfa_enrollment PRIMARY KEY (id),
	CONSTRAINT uq_mfa_enrollment_uid UNIQUE (uid)
) COMMENT='待确认MFA绑定';

CREATE INDEX ix_mfa_enrollment_identity_id ON mfa_enrollment (identity_id);

CREATE INDEX ix_mfa_enrollment_session_id ON mfa_enrollment (session_id);

CREATE TABLE mfa_factor (
	encrypted_secret TEXT NOT NULL COMMENT '受控Fernet加密TOTP秘密',
	enabled BOOL NOT NULL COMMENT '本人确认后才启用',
	last_used_step INTEGER NOT NULL COMMENT '已消费的最大TOTP时间步',
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开UUID',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	identity_id BIGINT UNSIGNED NOT NULL COMMENT '所属身份内部键',
	CONSTRAINT pk_mfa_factor PRIMARY KEY (id),
	CONSTRAINT uq_mfa_factor_identity_id UNIQUE (identity_id),
	CONSTRAINT uq_mfa_factor_uid UNIQUE (uid)
) COMMENT='本人确认的自愿MFA因子';

CREATE INDEX ix_mfa_factor_identity_id ON mfa_factor (identity_id);

CREATE TABLE policy (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	name VARCHAR(160) NOT NULL COMMENT '资源显示名称',
	scenario VARCHAR(120) NOT NULL COMMENT '业务场景标识',
	business_domain VARCHAR(32) COMMENT 'Workflow 所属业务域' DEFAULT NULL,
	description TEXT NOT NULL COMMENT '资源说明',
	check_requirements JSON COMMENT '发布检查要求',
	active_version INTEGER COMMENT '当前生效版本号',
	rollout_publication_id BIGINT UNSIGNED COMMENT '当前灰度配置的不可变回执键',
	paused BOOL NOT NULL COMMENT '暂停新正式执行；保留当前发布版本' DEFAULT '0',
	lifecycle_revision INTEGER NOT NULL COMMENT '暂停发布状态控制修订' DEFAULT '1',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_policy PRIMARY KEY (id),
	CONSTRAINT uq_policy_tenant_id UNIQUE (tenant_id, scenario),
	CONSTRAINT uq_policy_uid UNIQUE (uid)
) COMMENT='策略入口';

CREATE INDEX idx_policy_tenant_business_domain ON policy (tenant_id, business_domain);

CREATE INDEX ix_policy_rollout_publication_id ON policy (rollout_publication_id);

CREATE INDEX ix_policy_tenant_id ON policy (tenant_id);

CREATE TABLE policy_change (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	origin VARCHAR(24) NOT NULL COMMENT '可信候选来源' DEFAULT 'HUMAN_UI',
	base_version INTEGER COMMENT '候选基线版本号',
	schema_version INTEGER COMMENT '候选固定格式版本；旧未声明为空',
	bundle JSON NOT NULL COMMENT '可编辑候选策略包',
	content_digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	check_report JSON COMMENT '固定检查报告',
	created_by BIGINT UNSIGNED NOT NULL COMMENT '创建者内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_policy_change PRIMARY KEY (id),
	CONSTRAINT uq_policy_change_uid UNIQUE (uid)
) COMMENT='受管理候选';

CREATE INDEX ix_change_policy_schema_created ON policy_change (tenant_id, policy_id, schema_version, created_at, id);

CREATE INDEX ix_change_schema_created ON policy_change (tenant_id, schema_version, created_at, id);

CREATE INDEX ix_policy_change_created_by ON policy_change (created_by);

CREATE INDEX ix_policy_change_policy_id ON policy_change (policy_id);

CREATE INDEX ix_policy_change_tenant_id ON policy_change (tenant_id);

CREATE TABLE policy_review (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	change_id BIGINT UNSIGNED NOT NULL COMMENT '候选内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	content_digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	base_version INTEGER COMMENT '候选基线版本号',
	report_digest VARCHAR(64) COMMENT '固定报告摘要',
	decision VARCHAR(16) NOT NULL COMMENT '人工审核决策' DEFAULT 'APPROVE',
	reason VARCHAR(2000) COMMENT '人工操作原因',
	reviewer_id BIGINT UNSIGNED NOT NULL COMMENT '审核者内部键',
	reviewed_at DATETIME(6) NOT NULL COMMENT '审核时间；UTC',
	CONSTRAINT pk_policy_review PRIMARY KEY (id),
	CONSTRAINT uq_policy_review_change_id UNIQUE (change_id, revision),
	CONSTRAINT uq_policy_review_uid UNIQUE (uid)
) COMMENT='人工审核';

CREATE INDEX ix_policy_review_reviewer_id ON policy_review (reviewer_id);

CREATE TABLE policy_version (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	version INTEGER NOT NULL COMMENT '不可变版本号',
	bundle JSON NOT NULL COMMENT '不可变策略包正文',
	content_digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	change_id BIGINT UNSIGNED NOT NULL COMMENT '候选内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_policy_version PRIMARY KEY (id),
	CONSTRAINT uq_policy_version_policy_id UNIQUE (policy_id, version)
) COMMENT='不可变策略版本';

CREATE INDEX ix_policy_version_change_id ON policy_version (change_id);

CREATE INDEX ix_policy_version_tenant_id ON policy_version (tenant_id);

CREATE TABLE publication (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '策略内部键',
	change_id BIGINT UNSIGNED COMMENT '候选内部键',
	version INTEGER NOT NULL COMMENT '不可变版本号',
	previous_version INTEGER COMMENT '操作前生效版本号',
	rollout_action VARCHAR(16) COMMENT '灰度操作类型',
	rollout_bps INTEGER COMMENT '操作后候选份额，单位为万分之一',
	idempotency_key VARCHAR(120) NOT NULL COMMENT '请求幂等键',
	request_digest VARCHAR(64) NOT NULL COMMENT '规范化请求摘要',
	content_digest VARCHAR(64) NOT NULL COMMENT '规范化内容摘要',
	mirror_status VARCHAR(20) NOT NULL COMMENT '历史Git镜像状态；不参与新发布',
	mirror_attempted_at DATETIME(6) COMMENT '历史Git镜像尝试时间；UTC',
	commit_sha VARCHAR(64) COMMENT '历史Git提交标识；不参与新发布',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_publication PRIMARY KEY (id),
	CONSTRAINT uq_publication_tenant_id UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_publication_uid UNIQUE (uid)
) COMMENT='发布与回退回执';

CREATE INDEX ix_publication_change_id ON publication (change_id);

CREATE INDEX ix_publication_mirror_status ON publication (mirror_status);

CREATE INDEX ix_publication_policy_id ON publication (policy_id);

CREATE INDEX ix_publication_tenant_id ON publication (tenant_id);

CREATE TABLE refresh_credential (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	session_id BIGINT UNSIGNED NOT NULL COMMENT '所属会话内部键',
	generation INTEGER NOT NULL COMMENT '单调轮换代数',
	token_hash VARCHAR(64) NOT NULL COMMENT '高熵刷新凭据SHA256摘要',
	issued_at DATETIME(6) NOT NULL COMMENT '签发UTC',
	expires_at DATETIME(6) NOT NULL COMMENT '继承首次登录固定截止UTC',
	consumed_at DATETIME(6) COMMENT '单次消费UTC',
	CONSTRAINT pk_refresh_credential PRIMARY KEY (id),
	CONSTRAINT uq_refresh_credential_session_id UNIQUE (session_id, generation),
	CONSTRAINT uq_refresh_credential_token_hash UNIQUE (token_hash)
) COMMENT='单次刷新凭据';

CREATE INDEX ix_refresh_credential_session_id ON refresh_credential (session_id);

CREATE TABLE result_delivery (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	policy_id BIGINT UNSIGNED COMMENT '策略内部键',
	policy_version INTEGER COMMENT '固定策略版本号',
	output_id VARCHAR(64) NOT NULL COMMENT '策略内输出标识',
	kind VARCHAR(16) NOT NULL COMMENT '资源或执行类型',
	event_id VARCHAR(80) NOT NULL COMMENT '稳定外部事件标识',
	last_attempt_at DATETIME(6) COMMENT '最近一次实际投递尝试开始时间；UTC',
	destination_uid VARCHAR(36) COMMENT '冻结目标公开标识',
	target JSON NOT NULL COMMENT '固定输出配置与连接快照',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	redis_command JSON COMMENT '固定Redis命令',
	payload_digest VARCHAR(64) NOT NULL COMMENT '载荷内容摘要',
	status VARCHAR(20) NOT NULL COMMENT '业务状态',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	max_attempts INTEGER NOT NULL COMMENT '最大尝试次数',
	token VARCHAR(64) COMMENT '尝试隔离令牌',
	lease_until DATETIME(6) COMMENT '当前租约截止时间；UTC',
	next_attempt_at DATETIME(6) NOT NULL COMMENT '下次尝试时间；UTC',
	deadline DATETIME(6) NOT NULL COMMENT '执行截止时间；UTC',
	expires_at DATETIME(6) COMMENT '失效时间；UTC',
	error_code VARCHAR(80) COMMENT '机器错误码',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	sent_at DATETIME(6) COMMENT '外部发送确认时间；UTC',
	CONSTRAINT pk_result_delivery PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_tenant_id UNIQUE (tenant_id, run_id, output_id),
	CONSTRAINT uq_result_delivery_uid UNIQUE (uid)
) COMMENT='新结果投递意图';

CREATE INDEX ix_result_delivery_actor_id ON result_delivery (actor_id);

CREATE INDEX ix_result_delivery_created ON result_delivery (tenant_id, created_at, id);

CREATE INDEX ix_result_delivery_destination ON result_delivery (tenant_id, destination_uid, created_at, id);

CREATE INDEX ix_result_delivery_due ON result_delivery (status, next_attempt_at, lease_until);

CREATE INDEX ix_result_delivery_next ON result_delivery (next_attempt_at, status, id);

CREATE INDEX ix_result_delivery_policy ON result_delivery (tenant_id, policy_id, created_at);

CREATE INDEX ix_result_delivery_policy_id ON result_delivery (policy_id);

CREATE INDEX ix_result_delivery_run ON result_delivery (tenant_id, run_id);

CREATE INDEX ix_result_delivery_run_id ON result_delivery (run_id);

CREATE TABLE result_delivery_attempt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	delivery_id BIGINT UNSIGNED NOT NULL COMMENT '投递意图内部键',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	status VARCHAR(20) NOT NULL COMMENT '业务状态',
	started_at DATETIME(6) NOT NULL COMMENT '开始时间；UTC',
	ended_at DATETIME(6) COMMENT '结束时间；UTC',
	error_code VARCHAR(80) COMMENT '机器错误码',
	receipt JSON COMMENT '固定外部确认回执',
	CONSTRAINT pk_result_delivery_attempt PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_attempt_delivery_id UNIQUE (delivery_id, attempt),
	CONSTRAINT uq_result_delivery_attempt_uid UNIQUE (uid)
) COMMENT='投递尝试';

CREATE INDEX ix_result_delivery_attempt_delivery_id ON result_delivery_attempt (delivery_id);

CREATE TABLE result_delivery_retry (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	delivery_id BIGINT UNSIGNED NOT NULL COMMENT '投递意图内部键',
	idempotency_key VARCHAR(120) NOT NULL COMMENT '请求幂等键',
	request_digest VARCHAR(64) NOT NULL COMMENT '规范化请求摘要',
	response JSON NOT NULL COMMENT '固定公开响应',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_result_delivery_retry PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_retry_tenant_id UNIQUE (tenant_id, actor_id, idempotency_key)
) COMMENT='人工补投幂等回执';

CREATE INDEX ix_result_delivery_retry_actor_id ON result_delivery_retry (actor_id);

CREATE INDEX ix_result_delivery_retry_delivery_id ON result_delivery_retry (delivery_id);

CREATE TABLE risk_list (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	code VARCHAR(64) NOT NULL COMMENT '租户内唯一的名单业务编码',
	name VARCHAR(120) NOT NULL COMMENT '资源显示名称',
	kind VARCHAR(16) NOT NULL COMMENT '资源或执行类型',
	description VARCHAR(2000) NOT NULL COMMENT '资源说明',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	revision INTEGER NOT NULL COMMENT '修订号',
	data_revision INTEGER NOT NULL COMMENT '名单数据修订号',
	fields JSON NOT NULL COMMENT '公开字段定义',
	match_fields JSON NOT NULL COMMENT '联合匹配字段定义',
	contract_digest VARCHAR(64) NOT NULL COMMENT '固定契约摘要',
	created_by BIGINT UNSIGNED NOT NULL COMMENT '创建者内部键',
	updated_by BIGINT UNSIGNED NOT NULL COMMENT '更新者内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间；UTC',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	CONSTRAINT pk_risk_list PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_tenant_code UNIQUE (tenant_id, code),
	CONSTRAINT uq_risk_list_uid UNIQUE (uid)
) COMMENT='名单定义';

CREATE INDEX ix_risk_list_created_by ON risk_list (created_by);

CREATE INDEX ix_risk_list_tenant_page ON risk_list (tenant_id, deleted_at, created_at, id);

CREATE INDEX ix_risk_list_updated_by ON risk_list (updated_by);

CREATE TABLE risk_list_entry (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	list_id BIGINT UNSIGNED NOT NULL COMMENT '所属名单内部键',
	`values` JSON NOT NULL COMMENT '规范化名单成员字段值',
	match_digest VARCHAR(64) NOT NULL COMMENT '规范化联合键摘要',
	active_match_digest VARCHAR(64) COMMENT '活动成员匹配摘要；软删除后为空',
	revision INTEGER NOT NULL COMMENT '修订号',
	reason VARCHAR(2000) NOT NULL COMMENT '人工操作原因',
	source VARCHAR(120) NOT NULL COMMENT '固定来源事实',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	expires_at DATETIME(6) COMMENT '失效时间；UTC',
	created_by BIGINT UNSIGNED NOT NULL COMMENT '创建者内部键',
	updated_by BIGINT UNSIGNED NOT NULL COMMENT '更新者内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间；UTC',
	deleted_at DATETIME(6) COMMENT '软删除时间；UTC；为空表示未删除',
	CONSTRAINT pk_risk_list_entry PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_entry_active_key UNIQUE (tenant_id, list_id, active_match_digest),
	CONSTRAINT uq_risk_list_entry_uid UNIQUE (uid)
) COMMENT='名单成员';

CREATE INDEX ix_risk_list_entry_created_by ON risk_list_entry (created_by);

CREATE INDEX ix_risk_list_entry_list_id ON risk_list_entry (list_id);

CREATE INDEX ix_risk_list_entry_page ON risk_list_entry (tenant_id, list_id, deleted_at, created_at, id);

CREATE INDEX ix_risk_list_entry_updated_by ON risk_list_entry (updated_by);

CREATE TABLE risk_list_revision (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	list_id BIGINT UNSIGNED NOT NULL COMMENT '所属名单内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	definition JSON NOT NULL COMMENT '固定名单定义',
	created_by BIGINT UNSIGNED NOT NULL COMMENT '创建者内部键',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_risk_list_revision PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_revision_identity UNIQUE (tenant_id, list_id, revision)
) COMMENT='名单定义历史';

CREATE INDEX ix_risk_list_revision_created_by ON risk_list_revision (created_by);

CREATE INDEX ix_risk_list_revision_list_id ON risk_list_revision (list_id);

CREATE TABLE risk_policy_result (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	event_id VARCHAR(80) NOT NULL COMMENT '稳定外部事件标识',
	run_id BINARY(16) NOT NULL COMMENT '运行公开UUID；保留事件证据引用',
	policy_id BINARY(16) COMMENT '策略公开UUID；保留事件证据引用',
	policy_version INTEGER COMMENT '固定策略版本号',
	request_id VARCHAR(120) NOT NULL COMMENT '请求幂等标识；不等同业务编号',
	execution_status VARCHAR(24) NOT NULL COMMENT '执行状态',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	payload_digest VARCHAR(64) NOT NULL COMMENT '载荷内容摘要',
	completed_at DATETIME(6) NOT NULL COMMENT '完成时间；UTC',
	CONSTRAINT pk_risk_policy_result PRIMARY KEY (id),
	CONSTRAINT uq_risk_policy_result_event UNIQUE (tenant_id, event_id),
	CONSTRAINT uq_risk_policy_result_uid UNIQUE (uid)
) COMMENT='策略结果记录';

CREATE TABLE role_delegation (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	grantor_role_id BIGINT UNSIGNED NOT NULL COMMENT '委派方角色内部键',
	target_role_id BIGINT UNSIGNED NOT NULL COMMENT '允许分配的角色内部键',
	CONSTRAINT pk_role_delegation PRIMARY KEY (id),
	CONSTRAINT uniq_role_delegation UNIQUE (grantor_role_id, target_role_id)
) COMMENT='显式角色委派';

CREATE INDEX ix_role_delegation_target_role_id ON role_delegation (target_role_id);

CREATE TABLE run (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	client_id BIGINT UNSIGNED NOT NULL COMMENT '接受请求的身份内部键',
	actor_id BIGINT UNSIGNED NOT NULL COMMENT '操作者内部键',
	kind VARCHAR(20) NOT NULL COMMENT '资源或执行类型',
	mode VARCHAR(24) NOT NULL COMMENT '执行模式',
	scenario VARCHAR(120) NOT NULL COMMENT '业务场景标识',
	request_id VARCHAR(120) NOT NULL COMMENT '请求幂等标识；不等同业务编号',
	business_id VARCHAR(160) COMMENT '执行业务编号；区分大小写并保留前导零',
	request_trace_id VARCHAR(36) COMMENT '请求追踪标识',
	source_kind VARCHAR(20) NOT NULL COMMENT '来源类型' DEFAULT 'UNKNOWN',
	source_message_id BIGINT UNSIGNED COMMENT '来源消息内部键；由应用维护',
	source_run_id BIGINT UNSIGNED COMMENT '来源运行内部键',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	policy_id BIGINT UNSIGNED COMMENT '策略内部键',
	policy_version INTEGER COMMENT '固定策略版本号',
	rollout_publication_id BIGINT UNSIGNED COMMENT '首次分流使用的回执键',
	rollout_decision JSON COMMENT '受理时固定的分桶与版本证据',
	candidate_change_id BIGINT UNSIGNED COMMENT '候选内部键；由应用维护',
	candidate_revision INTEGER COMMENT '候选固定修订号',
	bundle_digest VARCHAR(64) NOT NULL COMMENT '策略包内容摘要',
	delivery_snapshot JSON COMMENT '接受时冻结的独立投递目标；不改写流程包摘要' DEFAULT NULL,
	agent_profile_ref VARCHAR(33) COMMENT '固定快照的去连字符Profile标识；空值仅表示旧无绑定运行' DEFAULT '!',
	bundle JSON NOT NULL COMMENT '不可变策略包正文',
	inputs JSON NOT NULL COMMENT '接受时固定的输入',
	permissions JSON NOT NULL COMMENT '接受时固定的权限快照',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	dispatch_state VARCHAR(16) NOT NULL COMMENT '后台派发状态',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	max_attempts INTEGER NOT NULL COMMENT '最大尝试次数' DEFAULT '3',
	attempt_token VARCHAR(64) COMMENT '当前尝试隔离令牌',
	lease_until DATETIME(6) COMMENT '当前租约截止时间；UTC',
	deadline DATETIME(6) COMMENT '执行截止时间；UTC，NULL表示Agent无总时限',
	as_of_time DATETIME(6) NOT NULL COMMENT '固定证据截止时间；UTC',
	next_attempt_at DATETIME(6) NOT NULL COMMENT '下次尝试时间；UTC',
	last_dispatch_at DATETIME(6) COMMENT '最近派发时间；UTC',
	result JSON COMMENT '固定结果正文',
	fallback_result JSON COMMENT '终态固定的兜底结果；不覆盖真实执行结果',
	trace JSON COMMENT '脱敏执行轨迹',
	error JSON COMMENT '脱敏错误事实',
	pause_payload JSON COMMENT '人工暂停载荷',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	completed_at DATETIME(6) COMMENT '完成时间；UTC',
	CONSTRAINT pk_run PRIMARY KEY (id),
	CONSTRAINT uq_run_tenant_id UNIQUE (tenant_id, client_id, kind, scenario, request_id),
	CONSTRAINT uq_run_uid UNIQUE (uid)
) COMMENT='统一权威运行';

CREATE INDEX ix_run_actor_id ON run (actor_id);

CREATE INDEX ix_run_agent_profile ON run (tenant_id, agent_profile_ref, actor_id);

CREATE INDEX ix_run_business_lookup ON run (tenant_id, business_id, kind, scenario, created_at, id);

CREATE INDEX ix_run_client_id ON run (client_id);

CREATE INDEX ix_run_dispatch ON run (kind, status, next_attempt_at, last_dispatch_at);

CREATE INDEX ix_run_kind_status_created ON run (tenant_id, kind, status, created_at, id);

CREATE INDEX ix_run_kind_status_deadline ON run (kind, status, deadline);

CREATE INDEX ix_run_policy_created ON run (tenant_id, policy_id, created_at, id);

CREATE INDEX ix_run_policy_id ON run (policy_id);

CREATE INDEX ix_run_rollout_publication_id ON run (rollout_publication_id);

CREATE INDEX ix_run_status_lease ON run (status, lease_until, kind, id);

CREATE INDEX ix_run_tenant_created ON run (tenant_id, created_at, id);

CREATE TABLE run_access_context (
	run_id BIGINT UNSIGNED NOT NULL COMMENT '共享Run内部主键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	application_id BIGINT UNSIGNED NOT NULL COMMENT '接受应用内部键',
	credential_id BIGINT UNSIGNED NOT NULL COMMENT '签发来源；普通轮换不取消既有运行',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '接受时固定目标策略内部键',
	authz_revision INTEGER NOT NULL COMMENT '接受时授权修订，仅用于追溯',
	scopes JSON NOT NULL COMMENT '请求scope接受上限',
	allowed_output_paths JSON NOT NULL COMMENT '接受时字段上限',
	fixed_projection JSON NOT NULL COMMENT '接受时有限输出类型边界，不含bundle',
	budgets JSON NOT NULL COMMENT '接受时固定预算',
	deadline DATETIME(6) NOT NULL COMMENT '接受时固定截止；重试不延长',
	CONSTRAINT pk_run_access_context PRIMARY KEY (run_id)
) COMMENT='运行固定授权上限';

CREATE INDEX ix_run_access_application_policy ON run_access_context (application_id, policy_id, run_id);

CREATE INDEX ix_run_access_context_credential_id ON run_access_context (credential_id);

CREATE INDEX ix_run_access_context_policy_id ON run_access_context (policy_id);

CREATE INDEX ix_run_access_deadline_tenant_app ON run_access_context (deadline, tenant_id, application_id, run_id);

CREATE TABLE run_attempt (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	token VARCHAR(64) NOT NULL COMMENT '尝试隔离令牌',
	status VARCHAR(24) NOT NULL COMMENT '业务状态',
	started_at DATETIME(6) NOT NULL COMMENT '开始时间；UTC',
	ended_at DATETIME(6) COMMENT '结束时间；UTC',
	environment JSON COMMENT '领取进程与运行依赖环境快照',
	failure_evidence JSON COMMENT '固定失败证据',
	CONSTRAINT pk_run_attempt PRIMARY KEY (id),
	CONSTRAINT uq_run_attempt_run_id UNIQUE (run_id, attempt)
) COMMENT='Worker 尝试证据';

CREATE TABLE run_snapshot (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	run_id BIGINT UNSIGNED NOT NULL COMMENT '运行内部键',
	snapshot_key VARCHAR(200) NOT NULL COMMENT '运行内固定证据键',
	payload JSON NOT NULL COMMENT '固定业务载荷',
	attempt INTEGER NOT NULL COMMENT '执行尝试序号',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_run_snapshot PRIMARY KEY (id),
	CONSTRAINT uq_run_snapshot_run_id UNIQUE (run_id, snapshot_key)
) COMMENT='固定来源快照';

CREATE INDEX ix_run_snapshot_run_id ON run_snapshot (run_id);

CREATE TABLE schedule (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	creation_key_digest VARCHAR(64) COMMENT '创建者及幂等键摘要；未提供键的请求为空',
	creation_input_digest VARCHAR(64) COMMENT '幂等创建时的原始定义摘要；后续编辑不改变',
	name VARCHAR(160) NOT NULL COMMENT '资源显示名称',
	definition JSON NOT NULL COMMENT '计划定义与业务预算',
	enabled BOOL NOT NULL COMMENT '是否允许新使用',
	revision INTEGER NOT NULL COMMENT '修订号',
	service_identity_id BIGINT UNSIGNED NOT NULL COMMENT '后台服务身份内部键',
	next_run_at DATETIME(6) NOT NULL COMMENT '下次计划时间；UTC',
	effective_at DATETIME(6) NOT NULL COMMENT '当前计划开始生效时间；UTC',
	active_run_id BIGINT UNSIGNED COMMENT '当前占用运行内部键；由应用维护',
	scan_cursor JSON COMMENT '已提交的扫描续作游标',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_schedule PRIMARY KEY (id),
	CONSTRAINT uq_schedule_creation_key UNIQUE (tenant_id, creation_key_digest),
	CONSTRAINT uq_schedule_uid UNIQUE (uid)
) COMMENT='计划定义及游标';

CREATE INDEX ix_schedule_due ON schedule (enabled, next_run_at);

CREATE INDEX ix_schedule_service_identity_id ON schedule (service_identity_id);

CREATE INDEX ix_schedule_tenant ON schedule (tenant_id, created_at);

CREATE TABLE schedule_trigger (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部物理行键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '稳定公开资源UUID；不作为内部关联键',
	schedule_id BIGINT UNSIGNED NOT NULL COMMENT '计划内部键',
	revision INTEGER NOT NULL COMMENT '修订号',
	trigger_key VARCHAR(160) NOT NULL COMMENT '计划触发幂等键',
	input_digest VARCHAR(64) NOT NULL COMMENT '输入内容摘要',
	scheduled_for DATETIME(6) COMMENT '计划触发时间；UTC',
	window_start DATETIME(6) NOT NULL COMMENT '扫描窗口开始时间；UTC',
	window_end DATETIME(6) NOT NULL COMMENT '扫描窗口结束时间；UTC',
	status VARCHAR(32) NOT NULL COMMENT '业务状态',
	run_id BIGINT UNSIGNED COMMENT '运行内部键',
	details JSON NOT NULL COMMENT '脱敏详细事实',
	created_at DATETIME(6) NOT NULL COMMENT '创建时间；UTC',
	CONSTRAINT pk_schedule_trigger PRIMARY KEY (id),
	CONSTRAINT uq_schedule_trigger_key UNIQUE (schedule_id, trigger_key),
	CONSTRAINT uq_schedule_trigger_time UNIQUE (schedule_id, scheduled_for),
	CONSTRAINT uq_schedule_trigger_uid UNIQUE (uid)
) COMMENT='逻辑触发事实';

CREATE INDEX ix_schedule_trigger_run_id ON schedule_trigger (run_id);

CREATE INDEX ix_trigger_history ON schedule_trigger (schedule_id, created_at);

CREATE TABLE tenant_security_policy (
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户命名空间',
	revision INTEGER NOT NULL COMMENT '安全策略乐观锁修订',
	options JSON NOT NULL COMMENT '经SecurityPolicyOptions验证的配置',
	CONSTRAINT pk_tenant_security_policy PRIMARY KEY (tenant_id)
) COMMENT='安全策略与租户串行锁';

CREATE TABLE workflow_trigger (
	id BIGINT UNSIGNED NOT NULL COMMENT '内部主键' AUTO_INCREMENT,
	uid BINARY(16) NOT NULL COMMENT '公开触发器UUID' DEFAULT (UUID_TO_BIN(UUID())),
	tenant_id VARCHAR(64) NOT NULL COMMENT '可信租户',
	creation_key VARCHAR(64) NOT NULL COMMENT '租户操作者创建幂等摘要',
	creation_input_digest VARCHAR(64) NOT NULL COMMENT '首次创建参数摘要',
	kind VARCHAR(24) NOT NULL COMMENT 'HTTP或WEBSOCKET',
	name VARCHAR(160) NOT NULL COMMENT '实例名称',
	description VARCHAR(1000) NOT NULL COMMENT '实例说明' DEFAULT '',
	policy_id BIGINT UNSIGNED NOT NULL COMMENT '固定Workflow内部键',
	application_id BIGINT UNSIGNED NOT NULL COMMENT '认证接入应用内部键',
	enabled BOOL NOT NULL COMMENT '是否接受新事件' DEFAULT 0,
	revision INTEGER NOT NULL COMMENT '配置CAS修订' DEFAULT 1,
	created_at DATETIME(6) NOT NULL COMMENT '创建时间UTC' DEFAULT CURRENT_TIMESTAMP(6),
	updated_at DATETIME(6) NOT NULL COMMENT '最后修改时间UTC' DEFAULT CURRENT_TIMESTAMP(6),
	CONSTRAINT pk_workflow_trigger PRIMARY KEY (id),
	CONSTRAINT uniq_workflow_trigger_uid UNIQUE (uid),
	CONSTRAINT uniq_workflow_trigger_creation_key UNIQUE (creation_key)
) COMMENT='Workflow入站触发器';

CREATE INDEX idx_workflow_trigger_application_id ON workflow_trigger (application_id);

CREATE INDEX idx_workflow_trigger_directory ON workflow_trigger (tenant_id, kind, created_at, id);

CREATE INDEX idx_workflow_trigger_policy_id ON workflow_trigger (policy_id);

CREATE TABLE workflow_trigger_run (
	run_id BIGINT UNSIGNED NOT NULL COMMENT '共享运行内部键',
	trigger_id BIGINT UNSIGNED NOT NULL COMMENT '触发器内部键',
	trigger_revision INTEGER NOT NULL COMMENT '接受时修订',
	CONSTRAINT pk_workflow_trigger_run PRIMARY KEY (run_id)
) COMMENT='Workflow触发器运行归属';

CREATE INDEX idx_workflow_trigger_run_history ON workflow_trigger_run (trigger_id, run_id);
