> 2026-12-04：名单功能已下线。菜单、页面、HTTP接口、Agent工具、Workflow实时查询均不再开放。以下为历史实现说明，保留ORM、协议与审计记录用于已有数据兼容；不得据此重新接入运行入口。

# 名单领域模块

本模块提供黑名单、白名单定义和成员 CRUD、自定义字段、单字段/联合字段精确查询。名单类型只作为事实，是否放行、拒绝或评分由策略明确决定。MySQL 是权威数据源，Redis 只是可选缓存。

## 入口与职责

- `contracts.py`：严格请求/返回 DTO、字段类型、固定策略绑定和预算，不依赖策略模型。
- `keys.py`：字段验证、规范联合键和摘要；不依赖 MySQL 字符 collation。
- `models.py` / `repository.py`：SQLAlchemy ORM 与租户限定、行锁、有界投影。
- `ListService(session, autocommit=True)`：CRUD、精确历史、校验、原文匹配及审计。`autocommit=False` 只 flush，由 Agent 用例和工具回执共同提交或回滚。
- `ListQueryService(database, cache)`：独立查询与可选缓存。HTTP 调用 `match(list_id, query, actor)`；策略调用 `lookup(binding, values, context)`。
- `api/lists/router.py`：`/admin/platform/lists` 的 HTTP 适配。Agent 和 Runner 依赖业务服务，不反向调用路由。

依赖由装配层注入，业务方法不创建数据库/Redis 客户端。Runtime 拥有缓存连接和查询服务，在同一进程/事件循环中关闭。

## 字段、匹配与使用示例

以下为示意请求，字段名使用英文标识符、显示名支持中文：

```json
{
  "code": "merchant_devices",
  "name": "商户设备黑名单",
  "kind": "black",
  "fields": [
    {"name":"merchant_id","label":"商户编号","type":"string","required":true},
    {"name":"device_id","label":"设备编号","type":"string","required":true},
    {"name":"priority_level","label":"优先级","type":"integer","required":false}
  ],
  "match_fields": ["merchant_id","device_id"]
}
```

成员 `values` 按定义校验，添加时缺少必填、未知字段或类型错误均返回字段位置。匹配查询必须且只能提供全部 `match_fields`；缺键是错误，不扩大为部分匹配。文本区分大小写与空白，不默认格式化手机号或进行隐式类型转换。整数在 JavaScript 安全整数范围内；布尔和数值不混同，零和 false 有效。number 的 1/1.0（及正负零）按相同数值匹配。日期时间必须带时区，按 UTC 同一时刻比较。

同名单内未删除成员的键唯一，停用成员仍保留占位。软删除释放占位，允许重新加入同一键并产生新成员 ID，原正文/修订继续保留。新增可选字段兼容旧成员和策略绑定；有成员时禁止删除字段、改变类型、收紧必填或改变匹配键，不在请求中执行全量迁移。

初始资源上限：32 字段、8 匹配字段、单成员 16KiB、单文本 4096 字符、分页最多 100、成员页正文最多 1MiB。过大页面返回 `LIST_PAGE_TOO_LARGE`，要求缩小分页，不静默跳过记录。

## 权限与事务

元数据/定义读取需要 `read`；成员原文和匹配结果需要 `read + data.read`；相应修改额外需要 `edit`。正式策略查询基于已审核固定绑定与可信 `execute` 上下文，不能使用模型自填租户。Agent 授权范围由网关额外验证，业务服务本身不推断 Profile 权限。

写入先锁定该租户名单行，CAS 检查定义/成员 revision，单调增加 `data_revision`。业务修改、不可变定义修订及审计同事务；调用者模式可将 AgentToolReceipt 纳入相同事务。禁止持有事务等待 Redis/模型。名单软删除不擦除历史运行证据。通用 `/admin/platform/audits` 通过 AuditReader 在数据库投影阶段隐藏无 DATA_READ 身份的名单成员前后正文，仅返回事件元数据及 redacted 标志；拥有 DATA_READ 才读取完整审计原文，持久事实不改写。

匹配使用短名单锁，使 READ COMMITTED 下的名单修订与成员正文一致。真正未命中返回 `matched=false` 与空成员字段，不等于数据源错误；停用、删除和契约不兼容均明确失败。

## 可选 Redis 配置

默认关闭，完整业务流程不依赖 Redis 缓存。部署层设置以下变量，URL 不进入业务正文或模型可见配置：

```sh
# 示意，实际地址/认证由部署管理；建议独立缓存实例，非生产配置。
AGENT_PLATFORM_LIST_CACHE_ENABLED=true
AGENT_PLATFORM_LIST_CACHE_URL=redis://127.0.0.1:16379/2
AGENT_PLATFORM_LIST_CACHE_MAX_CONNECTIONS=10
AGENT_PLATFORM_LIST_CACHE_TIMEOUT_SECONDS=0.2
AGENT_PLATFORM_LIST_CACHE_TTL_SECONDS=60
AGENT_PLATFORM_LIST_CACHE_MAX_ENTRY_BYTES=32768
```

缓存实例应配置容量和可回收策略，与要求 `noeviction` 的结果投递回执存储隔离。关闭/故障/超时/损坏/超大缓存按 miss 回源；取消仍传播，不自动无限重试。客户端按进程和事件循环复用并有连接上限。

生产使用原生分片 Valkey 时设置 `AGENT_PLATFORM_LIST_CACHE_CLUSTER_ENABLED=true`，缓存 URL 指向集群发现端点的 DB 0。现有名单键按槽路由；并发等待、发现和读写共用同一次超时预算。集群客户端按节点维护连接池。TLS、ACL 及与 Broker 共用时的容量设置见[部署指南](../../../../docs/deployment-guide.md#生产-valkey-分片集群)。

每个新查询先读取 MySQL 当前 `data_revision`，缓存 key 包含租户、名单、修订、契约摘要与规范查询摘要。缓存 TTL 不超过成员到期边界。写后新的查询使用新修订，即使旧负缓存仍存在、旧读迟到回填也不会污染新查询。正确性不依赖 DEL 或失效通知送达。

并发查询与修改重叠时允许返回其读取到的一致修订；修改提交后开始的新查询必须看到新修订。缓存仍需一次元数据读取，只减少成员正文访问，不承诺未经测量的性能提升。

## 错误与历史

`ListErrorCode` 统一名单错误码，包括字段/缺键、重复成员、定义在用、契约不兼容、停用/不存在及响应预算。CAS 复用 `REVISION_CONFLICT`。错误不返回成员原文或底层数据库/Redis异常。

GET `/admin/platform/lists/{id}?revision=N` 精确读取定义历史，包括软删除后，不能把当前名称冒充旧名称。策略固定字段/匹配契约，实际成员集合实时读取。Runner 先持久化实际命中证据再消费，恢复/回放使用原快照，不访问当前名单补造历史事实。

## 验证

- `tests/unit/test_list_keys.py`：联合键、严格标量、零/false、时区、可选字段兼容和容量边界。
- `tests/integration/test_managed_lists.py`：真实本机 MySQL 的 CRUD、租户、CAS、并发唯一、NULL 软删除语义、回滚、定义兼容与到期。
- `tests/integration/test_list_cache.py`：真实 Redis 的正/负缓存、修改/停用/删除后可见、到期、旧读回填与故障回源。
- `tests/integration/test_list_http.py`：真实 MySQL + ASGI 的协议、动态字段错误与权限。

测试强制本机 13306 MySQL、16379 Redis，使用随机隔离租户，保留审计；不修改其他验收数据。运行命令与实际结果由任务验证记录保存。

## 数据库身份边界

名单与成员采用独立自增数字主键和公开 UUID；修订、成员及操作者的同库引用使用数字键。服务在租户范围内通过公开 UUID 读取父名单，后续成员查询直接使用父数字键。公开定义、固定绑定、匹配证据、审计和缓存键继续使用 UUID，避免同一业务配置受部署数据库自增序列影响。成员列表复用已解析父 UUID，不逐成员查询父资源。
