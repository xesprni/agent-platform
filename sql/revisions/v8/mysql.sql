-- 自动生成的增量结构，仅供对应版本升级核对。请由启动迁移器登记回执。
-- 来源为当前 ORM，继承目标环境默认引擎、字符集和排序规则。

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
	CONSTRAINT uq_bot_a2a_message_parent_id UNIQUE (parent_id),
	CONSTRAINT uq_bot_a2a_message_source_chat_id UNIQUE (source_chat_id, request_key),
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
