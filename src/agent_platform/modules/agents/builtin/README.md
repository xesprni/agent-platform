# 内置 Skill 安装材料

本目录只保存随代码分发的首次安装材料。正式 Skill 正文、附属文件、摘要和修订由 MySQL 的 AgentAsset/AgentAssetRevision 管理；运行挂载固定修订，不从本目录读取 latest。

## 入口与数据流

`BuiltinSkillInstaller(database, settings).install()` 读取配置选定的真实部署管理员，在短 ORM 事务中验证身份并调用 `AgentAssetService(..., autocommit=False).create_builtin_skill`。模板白名单由 `ZenJdmSkillTemplate` 装配，`SkillPackage` 统一校验路径和体积。首次创建的资产、首修订及审计原子提交，不引入模板历史表。

网页首次设置在新管理员的创建事务内安装指南。无人值守模式由 `python -m agent_platform.bootstrap.initialize` 准备 SDK 表、创建管理员并安装指南。已有库可单独补装指南。

```sh
uv run python -m agent_platform.entrypoints.install_builtin_skills
```

命令使用受控环境配置，示例不包含生产凭据。专用安装入口不创建账号、结构或 SDK 表。API/Worker 启动及 GET 请求不会触发安装。

## 重复执行与维护

固定命名空间下的“可信租户 + 模板键”派生稳定 UUID。名称或正文修改不改变安装身份，同名普通技能不会被覆盖。安装成功后可像普通 Skill 一样编辑、停用、软删除；重复安装只读返回原资产状态，不恢复删除或追加修订。用户显式绑定 Agent，当前运行的固定内容不变。

唯一键竞争结束失败事务后只在新事务读取一次成功结果，不重发创建。`BUILTIN_SKILL_ADMIN_REQUIRED` 表示配置对应账号不是有效部署管理员；`BUILTIN_SKILL_CONFLICT` 表示稳定标识冲突且无法读取本租户对应 Skill。数据库或输入错误不会打印 DSN、凭据或原始异常正文。

## 指南内容与验证

`zen-jdm/SKILL.md` 是入口；参考说明覆盖平台边界、配置和诊断。表达式附属示例由 `JdmContract.EXAMPLE_JSON` 同源装配，决策表与嵌套决策保存在 examples。

- `tests/unit/test_builtin_zen_jdm_skill.py`：包路径、运行投影、真实 ZEN 求值和平台编译。
- `web/src/features/policies/builtinZenJdmSkill.test.ts`：锁定 JDM 编辑器 schema。
- `tests/integration/test_builtin_skill_installation.py`：隔离 MySQL 的重复/并发安装、用户修改、软删、身份撤销、租户隔离及回滚。

参考链接为上游概念来源；本项目支持集合和嵌套上限仍以当前编译器契约与验证结果为准。发布新内容时不会自动升级已有业务资产。
