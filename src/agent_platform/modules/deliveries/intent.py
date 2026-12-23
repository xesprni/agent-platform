"""与运行终态同事务保存结果投递意图；本模块不访问任何外部目标。"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.kafka.models import KafkaInbox
from agent_platform.bootstrap.database import aware
from agent_platform.modules.deliveries.kafka_projection import KafkaMessageProjection
from agent_platform.modules.deliveries.mapping import freeze_redis
from agent_platform.modules.deliveries.models import DeliveryErrors, DeliveryStatus, ResultDelivery
from agent_platform.modules.deliveries.result_event import DeliveryMetadata, result_event_fields
from agent_platform.modules.deliveries.wallet_withdraw import (
    legacy_wallet_mapping,
    validate_legacy_score,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject, JsonValue
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.results import project_run_result
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JSON_OBJECT_LIST_ADAPTER


class DeliveryIntentService:
    """只处理明确发布了 outputs 的正式规则运行，旧包及模拟回放不外发。"""

    @staticmethod
    async def stage(session: AsyncSession, run: Run, now: datetime) -> None:
        """调用者已锁住 run；每个配置目标独立冻结失败事实，不阻碍其他目标。"""
        if run.kind != "RULE" or run.mode in {
            "SIMULATION", "REPLAY", "AGENT_SIMULATION", "AGENT_REPLAY"
        }:
            return
        delivery_config = run.delivery_snapshot if run.delivery_snapshot is not None else run.bundle
        outputs = JSON_OBJECT_LIST_ADAPTER.validate_python(delivery_config.get("outputs", []))
        if not outputs:
            return
        policy_uid = (
            await session.scalar(
                select(Policy.uid).where(
                    Policy.id == run.policy_id, Policy.tenant_id == run.tenant_id
                )
            )
            if run.policy_id is not None
            else None
        )
        source_message_uid = (
            await session.scalar(
                select(KafkaInbox.uid).where(
                    KafkaInbox.id == run.source_message_id, KafkaInbox.tenant_id == run.tenant_id
                )
            )
            if run.source_message_id is not None
            else None
        )
        source_run_uid = (
            await session.scalar(
                select(Run.uid).where(Run.id == run.source_run_id, Run.tenant_id == run.tenant_id)
            )
            if run.source_run_id is not None
            else None
        )
        for frozen_output in outputs:
            legacy_reference = (
                frozen_output.get("connection_ref")
                if frozen_output.get("kind") == "mysql"
                else None
            )
            legacy_mysql = legacy_reference is not None
            # 旧运行只读取原预算/范围；临时校验副本不能回写快照或用作投递目标。
            # 旧连接始终保留在失败回执中，避免新合同阻塞运行终态事务。
            output = ResultOutput.model_validate(
                {**frozen_output, "connection_ref": None} if legacy_mysql else frozen_output
            )
            if run.status not in output.statuses or (
                output.sources and run.source_kind not in output.sources
            ):
                continue
            connections = JSON_OBJECT_ADAPTER.validate_python(
                delivery_config.get("connections", {})
            )
            target_connection: JsonValue = None
            if isinstance(legacy_reference, str):
                target_connection = connections.get(legacy_reference)
            elif output.connection_ref is not None:
                target_connection = ConnectionSnapshot.model_validate(
                    connections[output.connection_ref]
                ).model_dump(mode="json")
            metadata: DeliveryMetadata = {
                "event_id": f"risk-result:{run.uid}",
                "result_id": run.uid,
                "run_id": run.uid,
                "business_id": run.business_id,
                "request_id": run.inputs.get("request_id", run.request_id)
                if run.mode == "REPROCESS"
                else run.request_id,
                "tenant_id": run.tenant_id,
                "scenario": run.scenario,
                "policy_id": policy_uid,
                "policy_version": run.policy_version,
                "bundle_digest": run.bundle_digest,
                "execution_status": run.status,
                "source_kind": run.source_kind,
                "source_message_id": source_message_uid,
                "source_run_id": source_run_uid,
                "error": run.error,
                "completed_at": aware(now).isoformat(),
            }
            payload = JSON_OBJECT_ADAPTER.validate_python(
                {
                    **result_event_fields(
                        bundle=run.bundle, result=run.result, fallback_result=run.fallback_result
                    ),
                    **metadata,
                }
            )
            command = None
            error_code = DeliveryErrors.MYSQL_LEGACY_TARGET if legacy_mysql else None
            metadata_map = delivery_config.get("metadata", {})
            metadata_map = metadata_map if isinstance(metadata_map, dict) else {}
            destination_metadata = metadata_map.get(output.id, {})
            destination_metadata = (
                destination_metadata if isinstance(destination_metadata, dict) else {}
            )
            blocked_code = destination_metadata.get("blocked")
            error_code = (
                DeliveryErrors.MYSQL_LEGACY_TARGET
                if legacy_mysql
                else blocked_code if isinstance(blocked_code, str) else None
            )
            association: JsonObject = {}
            try:
                kafka = output.kafka
                environment = output.wallet_withdraw_v1_environment
                if environment is not None:
                    kafka = legacy_wallet_mapping(environment)
                if kafka is not None:
                    association["run_uid"] = run.uid
                    event = payload
                    payload = {}
                    if environment is not None:
                        validate_legacy_score(event["result"])
                    context: JsonObject = {
                        "source": run.inputs,
                        "result": event["result"],
                        "event": {
                            **event,
                            "trace_id": run.request_trace_id or run.uid,
                            "result_source": project_run_result(
                                run.result, run.fallback_result
                            ).result_source,
                        },
                    }
                    frozen = KafkaMessageProjection(context, output.max_bytes).freeze(kafka)
                    if output.kafka is not None:
                        association["kafka_key"] = frozen.key
                    payload = frozen.body
                check_size(payload, output.max_bytes)
                if output.redis is not None:
                    command = freeze_redis(
                        output.redis,
                        JSON_OBJECT_ADAPTER.validate_python(
                            {
                                "source": run.inputs,
                                "result": payload["result"],
                                "event": payload,
                            }
                        ),
                    )
                    check_size(command, output.max_bytes)
            except DomainError as error:
                error_code = error_code or error.code
                if output.wallet_withdraw_v1_environment is not None and error.code.startswith(
                    "OUTPUT_"
                ):
                    error_code = DeliveryErrors.WALLET_CONTRACT
            session.add(
                ResultDelivery(
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    actor_id=run.actor_id,
                    policy_id=run.policy_id,
                    policy_version=run.policy_version,
                    output_id=output.id,
                    kind=output.kind,
                    event_id=f"risk-result:{run.uid}",
                    target=JSON_OBJECT_ADAPTER.validate_python(
                        {
                            **destination_metadata,
                            **association,
                            "output": frozen_output
                            if legacy_mysql
                            else output.model_dump(mode="json"),
                            "connection": target_connection,
                        }
                    ),
                    payload=payload,
                    redis_command=command,
                    payload_digest=digest(
                        {
                            "payload": payload,
                            "redis_command": command,
                            **(
                                {"kafka_key": association["kafka_key"]}
                                if "kafka_key" in association
                                else {}
                            ),
                        }
                    ),
                    status=DeliveryStatus.FAILED if error_code else DeliveryStatus.PENDING,
                    max_attempts=output.max_attempts,
                    next_attempt_at=now,
                    deadline=now + timedelta(seconds=output.retry_deadline_seconds),
                    expires_at=now + timedelta(seconds=output.redis.ttl_seconds)
                    if output.redis
                    else None,
                    error_code=error_code,
                )
            )
