"""内置工具单一目录：登记实际实现、稳定 wire 名和不可削弱的中断约束。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from agent_platform.modules.agents.tools.components import COMPONENT_TOOL_DESCRIPTIONS
from agent_platform.modules.agents.tools.connections import (
    CONNECTION_TOOL_DESCRIPTIONS,
    CONNECTION_TOOL_SCHEMAS,
    ConnectionToolPermissions,
)
from agent_platform.modules.agents.tools.database_receipts import (
    DATABASE_RECEIPT_TOOL_DESCRIPTIONS,
    DATABASE_RECEIPT_TOOL_SCHEMAS,
    DatabaseReceiptToolPermissions,
)
from agent_platform.modules.agents.tools.history import HISTORY_TOOL_SCHEMAS
from agent_platform.modules.agents.tools.policy_management import POLICY_MANAGEMENT_DESCRIPTIONS
from agent_platform.modules.agents.tools.rules import RULE_TOOL_SCHEMAS, RuleToolPermissions
from agent_platform.modules.agents.tools.skills import (
    SKILL_TOOL_DESCRIPTIONS,
    SKILL_TOOL_SCHEMAS,
    SkillToolPermissions,
)
from agent_platform.modules.connections.doris_schemas import (
    DatabaseToolNames,
    DescribeDorisTableQuery,
    DorisQueryCommand,
    DorisToolNames,
    ListDorisTablesQuery,
)
from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class BuiltinToolDescriptor:
    """目录是发现信息，不替代工具入口的实时授权和固定范围校验。"""

    name: str
    description: str
    schema: type[BaseModel]
    permissions: tuple[Permission, ...]
    family: Literal["rules", "doris", "database", "history", "data_operations", "connections", "database_receipts", "skills"]
    side_effect: bool = False
    forced_interrupt: bool = False
    analysis_allowed: bool = True

    @property
    def wire_name(self) -> str:
        return self.name.replace(".", "_")


class BuiltinToolRegistry:
    """工厂与配置服务共享此目录；没有未实现工具或自主审核入口。"""

    DESCRIPTIONS = {
        "rules.list": "列出授权策略",
        "rules.get": "读取固定版本或候选",
        "rules.create_draft": "创建策略候选",
        "rules.save_draft": "保存候选修订",
        "rules.check": "核验候选和运行证据",
        "rules.diff": "查看候选差异",
        "rules.simulate": "执行受控模拟",
        "rules.submit_review": "提交人工审核",
        "rules.publish": "发布已被人工批准的精确修订",
        "history.list": "分页查询授权窗口的历史运行",
        "history.trace": "查看固定历史轨迹",
        "history.replay": "用已有快照精确回放",
        "history.report": "从固定回放证据生成确定性分析报告",
        **POLICY_MANAGEMENT_DESCRIPTIONS,
        **COMPONENT_TOOL_DESCRIPTIONS,
    }
    DORIS_SCHEMAS: dict[str, type[BaseModel]] = {
        DorisToolNames.LIST_TABLES: ListDorisTablesQuery,
        DorisToolNames.DESCRIBE_TABLE: DescribeDorisTableQuery,
        DorisToolNames.QUERY: DorisQueryCommand,
    }

    @classmethod
    def entries(cls) -> tuple[BuiltinToolDescriptor, ...]:
        """只从真实服务契约装配；重复业务名或 wire 名属于开发错误。"""
        entries = [
            BuiltinToolDescriptor(
                name=name,
                description=cls.DESCRIPTIONS[name],
                schema=schema,
                permissions=(
                    RuleToolPermissions.REQUIRED[name],
                    *((Permission.DATA_READ,) if name == "rules.simulate" else ()),
                ),
                family="data_operations" if name.startswith("data_operations.") else "rules",
                side_effect=name not in RuleToolPermissions.READ_ONLY,
                forced_interrupt=name in RuleToolPermissions.FORCED_INTERRUPT,
                analysis_allowed=name not in RuleToolPermissions.FORCED_INTERRUPT,
            )
            for name, schema in RULE_TOOL_SCHEMAS.items()
        ]
        entries.extend(
            BuiltinToolDescriptor(
                name=name,
                description="读取授权 Doris 元数据或只读查询证据",
                schema=schema,
                permissions=(Permission.READ, Permission.DATA_READ, Permission.EXECUTE),
                family="doris",
            )
            for name, schema in cls.DORIS_SCHEMAS.items()
        )
        entries.append(
            BuiltinToolDescriptor(
                name=DatabaseToolNames.EXECUTE,
                description=(
                    "同一入口支持 MySQL 8、Doris 2和4，版本取自服务端绑定的固定连接修订；"
                    "旧未声明版本保留兼容，不接受模型指定或切换数据库版本。"
                    "按显式绑定的数据库账号权限执行单条 SQL，可产生 DML/DDL 副作用；"
                    "仅采集首个结果集；后续结果未读取时返回已受理且标记截断，不能据此认定整条命令完成。"
                    "返回表格、命令或已受理回执。结果未知时先核验执行身份和源端状态，"
                    "禁止自动更换调用标识重复执行。返回行数上限不限制修改行数。"
                ),
                schema=SqlExecutionCommand,
                permissions=(Permission.READ, Permission.EXECUTE),
                family="database",
                side_effect=True,
            )
        )
        entries.extend(
            BuiltinToolDescriptor(
                name=name,
                description=cls.DESCRIPTIONS[name],
                schema=schema,
                permissions=(
                    Permission.READ,
                    Permission.DATA_READ,
                    *((Permission.EXECUTE,) if name == "history.replay" else ()),
                ),
                family="history",
                side_effect=name in {"history.replay", "history.report"},
            )
            for name, schema in HISTORY_TOOL_SCHEMAS.items()
        )
        entries.extend(
            BuiltinToolDescriptor(
                name=name, description=CONNECTION_TOOL_DESCRIPTIONS[name], schema=schema,
                permissions=ConnectionToolPermissions.required(name), family="connections",
            )
            for name, schema in CONNECTION_TOOL_SCHEMAS.items()
        )
        entries.extend(
            BuiltinToolDescriptor(
                name=name, description=DATABASE_RECEIPT_TOOL_DESCRIPTIONS[name], schema=schema,
                permissions=DatabaseReceiptToolPermissions.required(name), family="database_receipts",
            )
            for name, schema in DATABASE_RECEIPT_TOOL_SCHEMAS.items()
        )
        entries.extend(
            BuiltinToolDescriptor(
                name=name, description=SKILL_TOOL_DESCRIPTIONS[name], schema=schema,
                permissions=SkillToolPermissions.required(name), family="skills",
                side_effect=name in SkillToolPermissions.MUTATING,
            )
            for name, schema in SKILL_TOOL_SCHEMAS.items()
        )
        if len({item.name for item in entries}) != len(entries) or len(
            {item.wire_name for item in entries}
        ) != len(entries):
            raise RuntimeError("内置工具名称发生碰撞")
        return tuple(entries)

    @classmethod
    def names(cls) -> frozenset[str]:
        return frozenset(item.name for item in cls.entries())

    @classmethod
    def require(cls, name: str) -> BuiltinToolDescriptor:
        """未知名称拒绝，不把未注册名称猜测为 Doris 或其他兜底实现。"""
        item = next((item for item in cls.entries() if item.name == name), None)
        if item is None:
            raise DomainError("AGENT_TOOL_DENIED", "工具目录包含未注册能力", 403)
        return item

    @classmethod
    def catalog(cls, actor: Actor) -> JsonObject:
        """只投影非秘密的目录与当前权限提示，不访问外部系统。"""
        actor.require(Permission.READ)
        return {
            "items": [
                {
                    "name": item.name,
                    "wire_name": item.wire_name,
                    "description": item.description,
                    "input_schema": item.schema.model_json_schema(),
                    "required_permissions": list(item.permissions),
                    "available": all(
                        permission in actor.permissions for permission in item.permissions
                    ),
                    "forced_interrupt": item.forced_interrupt,
                    "analysis_allowed": item.analysis_allowed,
                    "side_effect": item.side_effect,
                    "family": item.family,
                }
                for item in cls.entries()
            ]
        }
