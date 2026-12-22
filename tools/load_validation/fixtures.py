"""确定性合成策略和随机隔离登记；使用正式服务审核发布，不伪造业务状态。"""

from __future__ import annotations

from pydantic import JsonValue
from sqlalchemy.engine import URL

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import (
    ConnectionConfig,
    ConnectionSnapshot,
    PolicyBundle,
)
from tools.load_validation.config import Limits, LoadOptions
from tools.load_validation.report import ReportWriter
from tools.load_validation.synthetic_evidence import SyntheticSourceContract


def expected_score(sample: int, rulesets: int) -> int:
    """所有真实规则均参与结果，不能以空节点数量冒充规则负载。"""
    return rulesets * (2 * sample + 2 * Limits.HTTP_SAMPLE) + rulesets * (rulesets - 1) // 2


def build_bundle(connections: dict[str, ConnectionSnapshot], rulesets: int) -> PolicyBundle:
    """4个数据消费者共享2次采集；每规则是完整 input→expression→output JDM。"""
    if not 1 <= rulesets <= 32:
        raise ValueError("规则数超限")
    nodes: list[dict[str, JsonValue]] = []
    rules: dict[str, JsonValue] = {}
    for kind in ("sql", "http"):
        for suffix in ("a", "b"):
            nodes.append(
                {
                    "id": f"{kind}_{suffix}",
                    "kind": "data",
                    "config": {"operation_ref": kind},
                    "bindings": {"sample": "request.sample"} if kind == "sql" else {},
                }
            )
    bindings: dict[str, JsonValue] = {
        f"{kind}_{suffix}": f"nodes.{kind}_{suffix}.sample"
        for kind in ("sql", "http")
        for suffix in ("a", "b")
    }
    for index in range(rulesets):
        rule_id = f"rule_{index}"
        nodes.append(
            {
                "id": rule_id,
                "kind": "ruleset",
                "config": {
                    "rule_ref": f"{rule_id}.json",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            name: {"type": "integer", "x-feature-unit": "count"}
                            for name in bindings
                        },
                    },
                },
                "bindings": bindings.copy(),
            }
        )
        rules[f"{rule_id}.json"] = {
            "nodes": [
                {"id": "input", "type": "inputNode", "name": "输入", "position": {"x": 0, "y": 0}},
                {
                    "id": "expr",
                    "type": "expressionNode",
                    "name": "合成求和",
                    "position": {"x": 200, "y": 0},
                    "content": {
                        "expressions": [
                            {
                                "id": "score",
                                "key": "score",
                                "value": f"sql_a + sql_b + http_a + http_b + {index}",
                            }
                        ]
                    },
                },
                {
                    "id": "output",
                    "type": "outputNode",
                    "name": "输出",
                    "position": {"x": 400, "y": 0},
                },
            ],
            "edges": [
                {"id": "a", "sourceId": "input", "targetId": "expr"},
                {"id": "b", "sourceId": "expr", "targetId": "output"},
            ],
        }
    nodes.extend(
        [
            {
                "id": "aggregate",
                "kind": "aggregate",
                "bindings": {f"v{i}": f"nodes.rule_{i}.score" for i in range(rulesets)},
                "config": {"expressions": {"score": " + ".join(f"v{i}" for i in range(rulesets))}},
            },
            {"id": "result", "kind": "output", "bindings": {"score": "nodes.aggregate.score"}},
        ]
    )
    return PolicyBundle.model_validate(
        {
            "schema_version": 2,
            "graph": {"nodes": nodes, "edges": []},
            "rules": rules,
            "connections": {
                key: value.model_dump(mode="json") for key, value in connections.items()
            },
            "operations": {
                "sql": {
                    "connection_ref": "sql",
                    "query": (
                        "SELECT :sample AS sample, "
                        f"'{SyntheticSourceContract.SOURCE_LABEL}' AS server_version, "
                        f"'{SyntheticSourceContract.SAMPLE_TIME}' AS event_time, "
                        f"'{SyntheticSourceContract.SAMPLE_TIME}' AS available_at, "
                        f"'{SyntheticSourceContract.SAMPLE_TIME}' AS watermark"
                    ),
                    "outputs": {
                        "sample": "rows.0.sample",
                        "server_version": "rows.0.server_version",
                    },
                    "features": {
                        "sample": SyntheticSourceContract.feature("integer", "count", "rows.0."),
                        "server_version": SyntheticSourceContract.feature("string", "1", "rows.0."),
                    },
                    "max_rows": 1,
                    "max_bytes": 1024,
                    "timeout_seconds": 5,
                },
                "http": {
                    "connection_ref": "http",
                    "path": "/sample",
                    "outputs": {"sample": "sample"},
                    "features": {
                        "sample": SyntheticSourceContract.feature("integer", "count", "metadata."),
                    },
                    "max_rows": 1,
                    "max_bytes": 1024,
                    "timeout_seconds": 5,
                },
            },
        }
    )


class ExperimentFixture:
    """manifest先保存租户/身份标识，后登记资源；最终按这些精确ID停用。"""

    def __init__(self, database: Database, settings: Settings, writer: ReportWriter) -> None:
        self.database, self.settings, self.writer = database, settings, writer
        self.experiment_id = writer.directory.name
        self.actor = Actor(
            id=new_id(),
            tenant_id=f"load-{self.experiment_id}",
            username="load-synthetic",
            permissions=frozenset(
                permission.value
                for permission in Permission
                if permission != Permission.IDENTITY_MANAGE
            ),
        )
        self.scenario = f"load-{self.experiment_id}"
        self.connection_ids: list[str] = []
        self.bundle: PolicyBundle | None = None
        self.manifest: dict[str, JsonValue] = {
            "schema_version": 1,
            "experiment_id": self.experiment_id,
            "tenant_id": self.actor.tenant_id,
            "identity_id": self.actor.id,
            "scenario": self.scenario,
            "connection_ids": [],
            "status": "preparing",
            "cleanup": {"status": "pending"},
            "scope": "本机合成 embedded；同一MySQL实例独立源池；非生产表扫描/公网/API/Celery容量",
        }

    def checkpoint(self) -> None:
        """每个资源登记后刷新，异常及强杀留下恢复线索。"""
        self.manifest["connection_ids"] = list(self.connection_ids)
        self.writer.write_json("manifest.json", self.manifest)

    async def prepare(self, options: LoadOptions, url: URL, http_url: str) -> None:
        """平台登记与发布全部ORM；源SQL只读合成字面量，无DDL及业务表读取。"""
        self.checkpoint()
        async with self.database.sessions.begin() as session:
            session.add(
                Identity(
                    id=self.actor.id,
                    tenant_id=self.actor.tenant_id,
                    username=self.actor.username,
                    kind="human",
                    permissions=sorted(self.actor.permissions),
                    enabled=True,
                )
            )
        connections: dict[str, ConnectionSnapshot] = {}
        configs = {
            "sql": ConnectionConfig(
                host=url.host,
                port=url.port or options.platform_port,
                database=url.database,
                tls=False,
                pool_size=Limits.SOURCE_POOL_SIZE,
                max_overflow=0,
                source_max_connections=Limits.SOURCE_POOL_SIZE,
                source_max_concurrency=8,
                drain_timeout_seconds=2,
            ),
            "http": ConnectionConfig(
                base_url=http_url,
                pool_size=Limits.SOURCE_POOL_SIZE,
                max_overflow=0,
                source_max_connections=Limits.SOURCE_POOL_SIZE,
                source_max_concurrency=8,
                drain_timeout_seconds=2,
            ),
        }
        for kind in ("sql", "http"):
            async with self.database.sessions() as session:
                service = ConnectionService(session, self.settings)
                command = CreateConnectionCommand.model_validate(
                    {
                        "name": f"合成负载-{kind}",
                        "kind": kind,
                        "config": configs[kind],
                        "credential": CredentialInput(
                            username=url.username or "", password=url.password or ""
                        )
                        if kind == "sql"
                        else None,
                    }
                )
                row = await service.create(command, self.actor)
                self.connection_ids.append(row["id"])
                self.checkpoint()
                connections[kind] = await service.snapshot(row["id"], 1, self.actor)
        self.bundle = build_bundle(connections, options.rulesets)
        plan = PolicyCompiler().compile(self.bundle)
        self.manifest.update(
            {
                "bundle_digest": plan.bundle_digest,
                "graph_nodes": len(self.bundle.graph.nodes),
                "rulesets": options.rulesets,
                "jdm_nodes": options.rulesets * 3,
                "jdm_edges": options.rulesets * 2,
                "bundle_bytes": len(self.bundle.model_dump_json().encode()),
                "source_configs": {
                    kind: config.model_dump(mode="json") for kind, config in configs.items()
                },
            }
        )
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="本机合成负载", scenario=self.scenario), self.actor
            )
            self.manifest["policy_id"] = policy.id
            self.checkpoint()
            change = await rules.create(
                policy.id,
                CreateChangeCommand(bundle=self.bundle.model_dump(mode="json")),
                self.actor,
            )
            self.manifest["change_id"] = change.id
            self.checkpoint()
            revision = RevisionCommand(expected_revision=1)
            await rules.check(change.id, revision, self.actor)
            await rules.submit_review(change.id, revision, self.actor)
            await rules.approve(change.id, revision, self.actor)
            publication = await rules.publish(
                change.id, PublishCommand(idempotency_key=new_id()), self.actor
            )
            self.manifest["publication_id"] = publication.id
            self.checkpoint()
