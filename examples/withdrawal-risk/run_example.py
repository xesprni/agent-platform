"""验证并安装自包含提现风控示例；只创建草稿与模拟证据，不执行审核发布。"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from getpass import getpass
from pathlib import Path
from typing import Final

import httpx
from pydantic import BaseModel, Field, TypeAdapter

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.changes.checks import same_json_value
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.identity.session_contracts import MfaRequired
from agent_platform.modules.policies.compiler import PolicyCompiler, content_digest
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError, ExecutionContext


class ExamplePaths:
    """示例路径与本机API边界；文件夹不保存登录凭据。"""

    SOURCE: Final = Path(__file__).resolve().parent
    RECEIPT: Final = SOURCE.parents[1] / "artifacts/withdrawal-risk-example/install.json"
    API: Final = "http://127.0.0.1:8080/admin/riskcenter"
    CONSOLE: Final = "http://127.0.0.1:5173"
    PAGE_SIZE: Final = 100
    MAX_POLICIES: Final = 1000
    TIMEOUT_SECONDS: Final = 60


class FixedSample(BaseModel):
    """在运行前固定的完整输入和期望输出。"""

    id: str
    inputs: JsonObject
    expected_result: JsonObject


class InvalidSample(BaseModel):
    """输入契约错误不是风控业务拒绝，必须得到明确错误码。"""

    id: str
    inputs: JsonObject
    expected_error: str


class PolicyRecord(BaseModel):
    """安装时只使用API返回的策略身份、场景和检查门禁。"""

    id: str
    scenario: str
    active_version: int | None
    check_requirements: JsonObject | None


class PolicyPage(BaseModel):
    """分页扫描有明确上限，避免全量载入其他策略。"""

    items: list[PolicyRecord]
    total: int


class CandidateRecord(BaseModel):
    """复用前核验候选内容、状态及乐观锁，拒绝覆盖人工编辑。"""

    id: str
    revision: int
    status: str
    bundle: JsonObject
    check_report: JsonObject | None = None


class CandidatePage(BaseModel):
    """只允许一个与示例场景对应的候选，歧义时停止。"""

    items: list[CandidateRecord]
    total: int


class LoginUser(BaseModel):
    """仅按服务端返回的会话要求判断是否继续安装，旧响应沿用严格模式。"""

    mfa_required: bool = True


class LoginResponse(BaseModel):
    """令牌只在内存使用，不写入回执或日志。"""

    access_token: str = Field(repr=False)
    user: LoginUser


class RunRecord(BaseModel):
    """通过请求关联标识定位真实失败运行，不能将HTTP拒绝伪造为运行回执。"""

    id: str
    status: str
    request_trace_id: str | None
    error: JsonObject | None


class RunPage(BaseModel):
    """仅分页读取当前示例策略的失败模拟记录。"""

    items: list[RunRecord]


class NoDataSnapshots:
    """本例没有外部数据节点；意外取数应立即暴露而非使用伪造快照。"""

    async def get(self, key: str) -> JsonObject | None:
        """任何快照访问都表示示例边界发生变化。"""
        raise RuntimeError("无外部取数示例不应读取快照")

    async def put(self, key: str, value: JsonObject) -> None:
        """禁止将合成输入伪装成已采集的数据源快照。"""
        raise RuntimeError("无外部取数示例不应保存快照")


def load_object(name: str) -> JsonObject:
    """严格读取JSON对象，拒绝非JSON值。"""
    return TypeAdapter(JsonObject).validate_json(
        (ExamplePaths.SOURCE / name).read_text(encoding="utf-8")
    )


class WithdrawalExample:
    """复用平台编译与执行能力，离线验证和在线安装使用同一固定包。"""

    def __init__(self) -> None:
        self.bundle = PolicyBundle.model_validate(load_object("bundle.json")).model_dump(
            mode="json"
        )
        self.policy = CreatePolicyCommand.model_validate(load_object("policy.json"))
        self.samples = TypeAdapter(list[FixedSample]).validate_json(
            (ExamplePaths.SOURCE / "samples.json").read_text(encoding="utf-8")
        )
        self.invalid = TypeAdapter(list[InvalidSample]).validate_json(
            (ExamplePaths.SOURCE / "invalid-samples.json").read_text(encoding="utf-8")
        )
        if [item.model_dump() for item in self.samples] != [
            item.model_dump() for item in self.policy.check_requirements.fixed_samples
        ]:
            raise RuntimeError("固定样例与策略门禁定义不一致")

    async def verify(self) -> None:
        """真实ZEN执行所有样例；期望输出来自固定文件，不从实际结果生成。"""
        plan = PolicyCompiler().compile_snapshot(self.bundle)
        runner = PolicyRunner()
        now = datetime.now(UTC)
        context = ExecutionContext(
            tenant_id="offline-demo",
            actor_id="offline-demo",
            run_id="offline-demo",
            deadline=now + timedelta(seconds=ExamplePaths.TIMEOUT_SECONDS),
            as_of_time=now,
            attempt_token="offline-demo",
        )
        covered: set[str] = set()
        ruleset_ids = {node.id for node in plan.bundle.graph.nodes if node.kind == "ruleset"}
        for sample in self.samples:
            outcome = await runner.evaluate(plan, sample.inputs, context, NoDataSnapshots())
            if not same_json_value(outcome.result, sample.expected_result):
                raise RuntimeError(f"样例{sample.id}结果不匹配：{outcome.result}")
            for node in outcome.trace:
                if node["status"] != "OK":
                    raise RuntimeError(f"样例{sample.id}节点执行失败")
                if node["node_id"] in ruleset_ids:
                    value = node["output"]
                    code = value.get("rule_code") if isinstance(value, dict) else None
                    if not isinstance(code, str):
                        raise RuntimeError("规则集未返回规则编号")
                    covered.add(code)
        for invalid_sample in self.invalid:
            try:
                await runner.evaluate(plan, invalid_sample.inputs, context, NoDataSnapshots())
            except DomainError as error:
                if error.code != invalid_sample.expected_error:
                    raise RuntimeError(f"错误样例{invalid_sample.id}返回了意外错误码") from error
            else:
                raise RuntimeError(f"错误样例{invalid_sample.id}未拒绝")
        required: set[str] = set()
        for rule in plan.bundle.rules.values():
            nodes = rule["nodes"]
            if not isinstance(nodes, list):
                raise RuntimeError("JDM节点必须为数组")
            for node in nodes:
                if isinstance(node, dict) and node.get("type") == "decisionTableNode":
                    content = node.get("content")
                    rows = content.get("rules") if isinstance(content, dict) else None
                    if not isinstance(rows, list):
                        raise RuntimeError("规则表缺少行")
                    for row in rows:
                        code = row.get("_id") if isinstance(row, dict) else None
                        if not isinstance(code, str):
                            raise RuntimeError("规则行缺少编号")
                        required.add(code)
        if required - covered:
            raise RuntimeError(f"存在未覆盖规则：{sorted(required - covered)}")
        print(
            f"离线通过：{len(self.samples)}个固定样例，{len(self.invalid)}个错误样例，{len(required)}条规则含兜底全覆盖。"
        )

    async def install(self) -> None:
        """登录既有本机管理员，只创建本示例场景，保存47条模拟和检查证据。

        API调用无自动重试；回执每完成一步即保存。重复安装读取既有草稿，
        精确包或门禁发生变化时停止；不产生人工批准、不改变生效版本。
        """
        settings = Settings()
        password = (
            settings.bootstrap_password.get_secret_value()
            if settings.bootstrap_password is not None
            else getpass(f"请输入本机账号 {settings.bootstrap_username} 的密码：")
        )
        async with httpx.AsyncClient(
            base_url=ExamplePaths.API + "/",
            timeout=ExamplePaths.TIMEOUT_SECONDS,
            trust_env=False,
            transport=httpx.AsyncHTTPTransport(retries=0),
        ) as client:
            response = await client.post(
                "auth/login",
                json={
                    "tenant_id": settings.bootstrap_tenant_id,
                    "username": settings.bootstrap_username,
                    "password": password,
                },
            )
            if response.is_error:
                raise RuntimeError(f"本机登录失败，HTTP {response.status_code}")
            login = TypeAdapter(MfaRequired | LoginResponse).validate_json(response.content)
            if isinstance(login, MfaRequired):
                response = await client.post(
                    "auth/mfa/verify",
                    json={
                        "challenge_token": login.challenge_token,
                        "code": getpass("请输入验证器的六位动态码："),
                    },
                )
                if response.is_error:
                    raise RuntimeError(f"本机第二因素验证失败，HTTP {response.status_code}")
                login = LoginResponse.model_validate_json(response.content)
            elif login.user.mfa_required:
                raise RuntimeError("请先在本机管理台绑定验证器，再安装示例")
            client.headers["Authorization"] = "Bearer " + login.access_token
            await self._install_authenticated(client)

    async def _install_authenticated(self, client: httpx.AsyncClient) -> None:
        """所有身份与权限由HTTP入口验证，拒绝猜测或修改平台ORM状态。"""

        async def request(method: str, path: str, body: JsonObject | None = None) -> JsonObject:
            response = await client.request(method, path, json=body)
            if response.is_error:
                raise RuntimeError(f"{method} {path}失败，HTTP {response.status_code}")
            return TypeAdapter(JsonObject).validate_python(response.json())

        found: PolicyRecord | None = None
        for offset in range(0, ExamplePaths.MAX_POLICIES, ExamplePaths.PAGE_SIZE):
            page = PolicyPage.model_validate(
                await request("GET", f"policies?limit={ExamplePaths.PAGE_SIZE}&offset={offset}")
            )
            found = next((p for p in page.items if p.scenario == self.policy.scenario), None)
            if found or offset + len(page.items) >= page.total:
                break
        else:
            raise RuntimeError("策略扫描超过上限，请按场景人工定位")
        if found is None:
            found = PolicyRecord.model_validate(
                await request("POST", "policies", self.policy.model_dump(mode="json"))
            )
        if found.active_version is not None:
            raise RuntimeError("示例已发布，安装器不改变已发布策略")
        if not same_json_value(
            found.check_requirements, self.policy.check_requirements.model_dump(mode="json")
        ):
            raise RuntimeError("现有示例门禁已改变，拒绝覆盖")
        receipt: JsonObject = {
            "policy_id": found.id,
            "scenario": found.scenario,
            "fixed_sample_runs": {},
            "invalid_sample_runs": {},
        }
        self._save_receipt(receipt)
        candidates = CandidatePage.model_validate(
            await request("GET", f"changes?policy_id={found.id}&limit=2")
        )
        if candidates.total > 1:
            raise RuntimeError("现有示例有多个候选，拒绝猜测目标")
        candidate = (
            candidates.items[0]
            if candidates.items
            else CandidateRecord.model_validate(
                await request(
                    "POST",
                    f"policies/{found.id}/changes",
                    {"bundle": self.bundle, "base_version": None},
                )
            )
        )
        if candidate.status != "DRAFT" or content_digest(candidate.bundle) != content_digest(
            self.bundle
        ):
            raise RuntimeError("现有候选状态或内容改变，拒绝覆盖")
        receipt.update(
            change_id=candidate.id,
            revision=candidate.revision,
            bundle_digest=content_digest(candidate.bundle),
        )
        receipt["console_url"] = f"{ExamplePaths.CONSOLE}/policies/{found.id}?change={candidate.id}"
        self._save_receipt(receipt)
        runs: JsonObject = {}
        invalid_runs: JsonObject = {}
        for sample in self.samples:
            result = await request(
                "POST",
                f"changes/{candidate.id}/simulate",
                {
                    "expected_revision": candidate.revision,
                    "inputs": sample.inputs,
                    "business_id": sample.inputs["business_id"],
                },
            )
            if not same_json_value(result.get("result"), sample.expected_result):
                raise RuntimeError(f"在线样例{sample.id}未得到固定期望输出")
            run_id = result.get("run_id")
            if not isinstance(run_id, str):
                raise RuntimeError("模拟未返回运行ID")
            runs[sample.id] = run_id
            receipt["fixed_sample_runs"] = runs
            self._save_receipt(receipt)
        for invalid_sample in self.invalid:
            response = await client.post(
                f"changes/{candidate.id}/simulate",
                json={
                    "expected_revision": candidate.revision,
                    "inputs": invalid_sample.inputs,
                    "business_id": invalid_sample.inputs["business_id"],
                },
            )
            result = TypeAdapter(JsonObject).validate_python(response.json())
            error = result.get("error")
            if (
                response.status_code != 400
                or not isinstance(error, dict)
                or error.get("code") != invalid_sample.expected_error
            ):
                raise RuntimeError(f"在线错误样例{invalid_sample.id}未按契约失败")
            trace_id = result.get("trace_id")
            if not isinstance(trace_id, str):
                raise RuntimeError("错误响应缺少请求关联标识")
            failures = RunPage.model_validate(
                await request(
                    "GET", f"runs?policy_id={found.id}&kind=SIMULATION&status=FAILED&limit=100"
                )
            )
            matches = [run for run in failures.items if run.request_trace_id == trace_id]
            if (
                len(matches) != 1
                or not matches[0].error
                or matches[0].error.get("code") != invalid_sample.expected_error
            ):
                raise RuntimeError("未找到与错误响应匹配的持久失败运行")
            invalid_runs[invalid_sample.id] = matches[0].id
            receipt["invalid_sample_runs"] = invalid_runs
            self._save_receipt(receipt)
        checked = CandidateRecord.model_validate(
            await request(
                "POST",
                f"changes/{candidate.id}/check",
                {
                    "expected_revision": candidate.revision,
                    "fixed_sample_runs": runs,
                },
            )
        )
        if not checked.check_report or checked.check_report.get("passed") is not True:
            raise RuntimeError("真实固定样例门禁未通过")
        receipt.update(status=checked.status, check_report=checked.check_report)
        self._save_receipt(receipt)
        print("在线创建完成，草稿与真实模拟证据：" + str(receipt["console_url"]))

    @staticmethod
    def _save_receipt(receipt: JsonObject) -> None:
        """只保存非秘密定位信息；原子替换避免进程中断留下半份JSON。"""
        ExamplePaths.RECEIPT.parent.mkdir(parents=True, exist_ok=True)
        temporary = ExamplePaths.RECEIPT.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(ExamplePaths.RECEIPT)


async def main() -> None:
    """离线检查默认无副作用；安装必须显式选择。"""
    parser = argparse.ArgumentParser(description="提现风控完整示例验证/本机草稿安装")
    parser.add_argument("--install", action="store_true", help="同时创建本机草稿及模拟证据")
    options = parser.parse_args()
    example = WithdrawalExample()
    await example.verify()
    if options.install:
        await example.install()


if __name__ == "__main__":
    asyncio.run(main())
