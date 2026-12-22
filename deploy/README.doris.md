# 独立 Doris 验收环境

本环境仅用于本机集成测试，依据 [Apache Doris 官方快速启动](https://doris.apache.org/docs/dev/getting-started/quick-start/) 和 [官方启动脚本](https://doris.apache.org/files/start-doris.sh) 的 FE/BE 部署方式改写。固定 `apache/doris:fe-4.1.0` 与 `be-4.1.0`，已核实镜像 manifest 含原生 arm64/amd64。镜像标签与服务实际构建号分别记录，不把 MySQL 协议兼容测试当作 Doris 验收。

`compose.doris.yml` 使用独立 project/network，仅公开 `127.0.0.1:19030`。FE 上限 2GB、BE 上限 3GB，各 2CPU；FE 测试堆 1GB，BE JNI 堆 512MB、内部 mem_limit=2560M。原2G配置在本机长期运行后出现进程约2.06GB、连小型INSERT也被MEM_ALLOC_FAILED拒绝的实测，因此增加内部预算，仍低于容器上限。启动前确认 Docker 至少约 8GB 内存、磁盘充足，以及 `172.28.80.0/24` 不与现有网络重叠。不会停止或重建平台 MySQL/Redis/Kafka，不修改宿主 sysctl。FE 健康检查使用 `SHOW FRONTENDS`，避免 SELECT 依赖尚未启动的 BE 形成启动环。

```sh
docker compose -f deploy/compose.doris.yml up -d
docker compose -f deploy/compose.doris.yml exec -T fe mysql -h127.0.0.1 -P9030 -uroot -e 'SHOW FRONTENDS; SHOW BACKENDS;'
AGENT_PLATFORM_TEST_DORIS_URL='mysql+asyncmy://root@127.0.0.1:19030' uv run pytest tests/integration/test_doris_connector.py -q
```

两个节点都必须 Alive=true，且 BE Version 为实际 Doris 构建。测试每次创建随机数据库和只读账号，结束删除自己的数据库与账号。仅测试源初始化使用 Doris DDL；平台身份、连接、授权、run 与证据全部经 ORM/公开服务保存。第二项测试同时需要统一应用 MySQL 空库初始化完成和 `.env` 测试配置。

验证内容包括真实元数据、Decimal/时间类型、参数注入、行数/字节截断、源端只读账号、Agent Profile 绑定与实时授权、三种 Doris 工具、持久证据复用及撤权后拒绝。默认未设置 AGENT_PLATFORM_TEST_DORIS_URL 时跳过并明确标记，跳过不能作为通过证据。

关闭和删除本次独立测试环境：

```sh
docker compose -f deploy/compose.doris.yml down
```

此环境不挂持久卷，删除容器即丢弃测试数据。初始管理员为空密码，故端口严格绑定本机，不能用于生产。部署生产须另行配置真实只读身份、TLS、源端租户隔离、持久化与多副本，并通过平台服务端凭据解析接入。

## 长时间验收后的内存恢复

2026-10-27该独立BE连续运行约25小时后，进程使用2.54GB超过内部2.50GB上限，出现连4KB分配也被拒绝的MEM_ALLOC_FAILED，导致真实账号链路的INSERT返回结果未知。必须核对对应随机测试库和源端日志；不能修改平台UNKNOWN分类或自动重发原SQL来让测试变绿。

确认目标仍为本文件的独立本机测试环境、当前验收已停止后，可只重启现有BE容器释放累计进程内存，再等待SHOW BACKENDS报告新启动时间且Alive=true：

```sh
docker compose -f deploy/compose.doris.yml restart --no-deps --timeout 30 be
docker compose -f deploy/compose.doris.yml exec -T fe mysql -h127.0.0.1 -P9030 -uroot -e 'SHOW BACKENDS'
```

重启保留同一个容器的可写层，但不代表存在持久卷。不要使用down、rm、重建容器或清空目录；无需重启FE或平台MySQL/Redis/Kafka。环境恢复后使用新的随机fixture重跑，不复活或重发原未知run。此步骤只用于专用本机验收，不是生产Doris故障恢复方案。

## 本次实测记录

2026-10-23 在 Docker ARM64 / 12 CPU / 约 8GB 环境启动两节点，FE 和 BE 均 Alive=true，服务实际构建号均为 `doris-4.1.0-rc03-5960d4cea0e`。FE 官方镜像索引摘要为 `sha256:7334b8a83947edc3221b723c464a712bf343ca1800fbffcc0eb68985688a7d16`，BE 为 `sha256:fad11a3451600742b8ed048899c4cb041c847c64a93e4ce4cf4882de6169a964`。上述真实 Doris 集成命令结果为 **2 passed in 1.21s**，没有用跳过或 MySQL 替代通过。源端 TLS 与生产多副本故障转移不由此本机实验证明。
