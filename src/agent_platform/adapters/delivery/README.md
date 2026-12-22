# 外部结果适配器

`ResultSinkRegistry` 注册 Kafka、Redis、MySQL 三类固定实现。调用方提供有界租约和持久 SinkRequest；Kafka/Redis 使用服务端解析后的 PoolResource，MySQL 使用应用 Database.sessions；适配器不读取最新策略、不创建独立秘密存储、不创建无界池。

Redis 使用固定受信脚本，先预留幂等事实再写数据，脚本异常保留未知；MySQL 使用统一 Base 的同库结果表与注入的应用 ORM 会话；Kafka等待broker确认但仍允许跨进程重复。具体配置、错误与运维约束见 [投递模块](../../modules/deliveries/README.md)。
