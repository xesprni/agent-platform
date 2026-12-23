"""受管理检查门禁：只使用同候选不可变运行证据，不接受客户端自报通过。"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import Change
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, JsonValue
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.replay_coverage import replay_coverage
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import InputRejectedError
from agent_platform.shared.json import digest
from agent_platform.shared.schemas import JSON_OBJECT_LIST_ADAPTER


def same_json_value(actual: JsonValue, expected: JsonValue) -> bool:
    """JSON 数字 1 与 1.0 等价（ZEN 返回浮点数），布尔值不可误当 0/1 通过断言。"""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return isinstance(actual, bool) and isinstance(expected, bool) and actual == expected
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            same_json_value(actual[key], expected[key]) for key in actual
        )
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            same_json_value(left, right) for left, right in zip(actual, expected, strict=True)
        )
    return actual == expected


class CheckStatus(StrEnum):
    """未运行和不适用不得用成功替代。"""

    PASSED = "PASSED"
    FAILED = "FAILED"
    NOT_RUN = "NOT_RUN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class FixedSample(BaseModel):
    """固定样例由策略配置管理，期望业务输出不从模拟结果反向自动填充。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80)
    inputs: JsonObject
    expected_result: JsonObject


class CheckRequirements(BaseModel):
    """策略创建时固化的必需检查；默认仅编译，历史证据缺失仍显示 NOT_RUN。"""

    model_config = ConfigDict(extra="forbid")
    fixed_samples_required: bool = False
    historical_replay_required: bool = False
    fixed_samples: list[FixedSample] = Field(default_factory=list, max_length=50)
    minimum_replay_samples: int = Field(default=1, ge=1, le=100)
    minimum_replay_coverage: float = Field(default=1.0, ge=0, le=1)

    @model_validator(mode="after")
    def validate_samples(self) -> "CheckRequirements":
        """强制样例门禁必须有真实样本定义，且名称唯一。"""
        if self.fixed_samples_required and not self.fixed_samples:
            raise ValueError("要求固定样例时必须提供样例定义")
        if len({sample.id for sample in self.fixed_samples}) != len(self.fixed_samples):
            raise ValueError("固定样例 id 不得重复")
        return self


class CheckEvidence(BaseModel):
    """调用方只提交证据引用；服务端验证租户、候选、revision、摘要和真实结果。"""

    model_config = ConfigDict(extra="forbid")
    fixed_sample_runs: dict[str, str] = Field(default_factory=dict, max_length=50)
    replay_run_ids: list[str] = Field(default_factory=list, max_length=100)


class CheckEvidenceErrorCode(StrEnum):
    """检查证据引用被拒绝时返回给 API 和模型的公开错误码。"""

    MISMATCH = "CHECK_EVIDENCE_MISMATCH"
    UNKNOWN_FIXED_SAMPLE = "UNKNOWN_FIXED_SAMPLE"


class EvidenceChecker:
    """批量读取运行避免 N+1；纯证据比较不触发数据源或占用外部客户端。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def inspect(
        self, change: Change, requirements: CheckRequirements, evidence: CheckEvidence, actor: Actor
    ) -> list[JsonObject]:
        """在报告写入前拒绝错误引用，供调用方修正；已匹配的运行按实际结果计入报告。"""
        identifiers = set(evidence.fixed_sample_runs.values()) | set(evidence.replay_run_ids)
        if identifiers:
            actor.require(Permission.DATA_READ)
        rows = (
            (
                await self.session.scalars(
                    select(Run).where(
                        Run.uid.in_([parse_public_uid(value) for value in identifiers]),
                        RunService.visible_condition(actor),
                    )
                )
            ).all()
            if identifiers
            else []
        )
        by_id = {row.uid: row for row in rows}
        if set(by_id) != identifiers or any(
            row.policy_id != change.policy_id
            or row.bundle_digest != change.content_digest
            or row.candidate_change_id != change.id
            or row.candidate_revision != change.revision
            for row in rows
        ):
            raise InputRejectedError(
                CheckEvidenceErrorCode.MISMATCH,
                "证据必须属于本租户、策略和确切候选 revision",
                409,
                correction=(
                    "读取当前授权候选的 revision 和样例要求，核对已有模拟或回放返回的 run_id。"
                    "用该修订的证据重新调用检查；缺少所需证据时，在授权范围内补齐或向用户说明缺项。"
                ),
            )
        samples = {sample.id: sample for sample in requirements.fixed_samples}
        if not set(evidence.fixed_sample_runs).issubset(samples):
            raise InputRejectedError(
                CheckEvidenceErrorCode.UNKNOWN_FIXED_SAMPLE,
                "证据引用了策略未定义的固定样例",
                correction="核对策略 check_requirements.fixed_samples 中的 id，用对应的样例 id 作为 fixed_sample_runs 的键。",
            )
        fixed_details: list[JsonObject] = []
        for name, sample in samples.items():
            run_id = evidence.fixed_sample_runs.get(name)
            row = by_id.get(run_id) if run_id else None
            if row is not None and (
                row.kind != "SIMULATION" or digest(row.inputs) != digest(sample.inputs)
            ):
                raise InputRejectedError(
                    CheckEvidenceErrorCode.MISMATCH,
                    "模拟输入不属于指定固定样例",
                    409,
                    correction="核对样例的完整 inputs（含 business_id），将该候选修订上输入完全匹配的模拟 run_id 填入 fixed_sample_runs。",
                )
            status = CheckStatus.NOT_RUN
            if row is not None:
                status = CheckStatus.FAILED
                if row.status == RunStatus.SUCCEEDED and same_json_value(
                    row.result, sample.expected_result
                ):
                    status = CheckStatus.PASSED
            fixed_details.append(
                {
                    "sample_id": name,
                    "run_id": run_id,
                    "status": status,
                    "sample_digest": digest(sample.model_dump(mode="json")),
                }
            )
        fixed_status = CheckStatus.NOT_RUN
        if any(item["status"] == CheckStatus.FAILED for item in fixed_details):
            fixed_status = CheckStatus.FAILED
        elif fixed_details and all(item["status"] == CheckStatus.PASSED for item in fixed_details):
            fixed_status = CheckStatus.PASSED
        replays = [by_id[identifier] for identifier in dict.fromkeys(evidence.replay_run_ids)]
        source_ids = {row.inputs.get("source_run_id") for row in replays}
        if any(row.kind != "REPLAY" for row in replays) or len(source_ids) != len(replays):
            raise InputRejectedError(
                CheckEvidenceErrorCode.MISMATCH,
                "历史回放必须使用不同原始样本的真实回放运行",
                409,
                correction="在 replay_run_ids 中填写该候选修订的回放 run_id，每个 source_run_id 只选一次回放。",
            )
        replay_details: list[JsonObject] = []
        for row in replays:
            graph = row.bundle.get("graph", {})
            # 旧无分支门禁只统计 data；新控制流与报告统一包含名单证据。
            includes_lists = isinstance(graph, dict) and graph.get("control_flow_version") == 1
            data_coverage = replay_coverage(
                row.bundle, row.trace or [], include_lists=includes_lists
            )
            coverage = data_coverage.ratio if data_coverage.ratio is not None else 1.0
            passed = (
                row.status == RunStatus.SUCCEEDED
                and coverage >= requirements.minimum_replay_coverage
            )
            replay_details.append(
                {
                    "run_id": row.uid,
                    "source_run_id": str(row.inputs.get("source_run_id")),
                    "status": CheckStatus.PASSED if passed else CheckStatus.FAILED,
                    "coverage": coverage,
                    "data_coverage_status": data_coverage.status.value,
                }
            )
        replay_status = CheckStatus.NOT_RUN
        if replays:
            replay_status = CheckStatus.FAILED
            if len(replays) >= requirements.minimum_replay_samples and all(
                item["status"] == CheckStatus.PASSED for item in replay_details
            ):
                replay_status = CheckStatus.PASSED
        return JSON_OBJECT_LIST_ADAPTER.validate_python(
            [
                {
                    "name": "fixed_samples",
                    "required": requirements.fixed_samples_required,
                    "status": fixed_status,
                    "samples": fixed_details,
                },
                {
                    "name": "historical_replay",
                    "required": requirements.historical_replay_required,
                    "status": replay_status,
                    "samples": replay_details,
                    "labels_status": "NOT_AVAILABLE",
                    "message": "回放仅检查执行与覆盖，历史结论不是事实标签",
                },
            ]
        )
