"""单运行有界 DAG 调度，数据先持久固定再消费，规则错误不伪装成决策结论。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import JsonValue, ValidationError

from agent_platform.adapters.connectors.base import (
    ConnectorRegistry,
    FetchRequest,
    remaining_seconds,
)
from agent_platform.adapters.engines.base import ExpressionEvaluator, RuleExecutor
from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
from agent_platform.modules.lists.contracts import PolicyListBinding
from agent_platform.modules.lists.keys import ListKeyCodec
from agent_platform.modules.policies.compiler import (
    PreparedPlan,
    canonical_json,
    content_digest,
    read_path,
    validate_value,
)
from agent_platform.modules.policies.feature_contracts import (
    FeatureEvidence,
    feature_schema,
    window_bounds,
)
from agent_platform.modules.policies.feature_evaluator import (
    FeatureContractEvaluator,
    FeatureEvaluationRequest,
    FeatureOwner,
)
from agent_platform.modules.policies.list_lookup import (
    ListLookup,
    ListLookupSnapshot,
    list_input_schema,
    list_output_schema,
)
from agent_platform.modules.policies.llm.evidence import LlmEvidence
from agent_platform.modules.policies.llm.runtime_contracts import (
    LlmExecutionError,
    LlmNodeExecutor,
    LlmNodeRequest,
)
from agent_platform.modules.policies.llm.validation import llm_output_schema
from agent_platform.modules.policies.schemas import (
    ConnectionSnapshot,
    DataEnvelope,
    DataOperation,
    JsonObject,
    NodeKind,
    PolicyBundle,
    PolicyNode,
    QualityStatus,
)
from agent_platform.orchestration.control_state import ControlReason, PolicyControlState
from agent_platform.shared.contracts import DomainError, ExecutionContext, SnapshotStore
from agent_platform.shared.errors import ExecutionFailurePolicy
from agent_platform.shared.execution_errors import (
    ClassifiedExecutionError,
    ExecutionErrorBoundary,
    FailureOrigin,
)
from agent_platform.shared.observability.contracts import (
    Degradation,
    FieldLabels,
    MetricName,
    MetricsRecorder,
    NodeLabels,
    NodeQuality,
    Observation,
)
from agent_platform.shared.observability.contracts import (
    NodeKind as MetricNodeKind,
)
from agent_platform.shared.observability.registry import NullMetrics
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


@dataclass(frozen=True, kw_only=True)
class RunnerOptions:
    """运行时限制不能由业务节点覆盖；replay 模式绝不访问外部来源。"""

    max_concurrency: int = 8
    max_input_bytes: int = 1048576
    max_node_bytes: int = 1048576
    replay: bool = False


@dataclass(frozen=True, kw_only=True)
class EvaluationOutcome:
    """成功结果与稳定拓扑顺序 trace，耗时仅用于观察而非业务合并顺序。"""

    result: JsonObject
    trace: list[JsonObject]
    bundle_digest: str


class EvaluationError(ClassifiedExecutionError):
    """失败也携带可审计 trace，供服务层连同失败终态持久保存。"""

    def __init__(
        self,
        code: str,
        message: str,
        trace: list[JsonObject],
        *,
        origin: FailureOrigin = FailureOrigin.EXECUTION,
    ) -> None:
        super().__init__(DomainError(code, message), origin)
        self.trace = trace


@dataclass
class NodeResult:
    """运行内节点结果，不作为可共享的跨运行状态。"""

    value: JsonObject = field(default_factory=dict)
    status: QualityStatus = QualityStatus.OK
    error_code: str | None = None
    evidence_key: str | None = None
    engine_trace: JsonValue = None
    llm_evidence: JsonObject | None = None
    workflow_input: JsonObject | None = None
    elapsed_ms: float = 0
    field_evidence: dict[str, FeatureEvidence] = field(default_factory=dict)
    failure_origin: FailureOrigin = FailureOrigin.EXECUTION
    control_flow: JsonObject | None = None
    consumed_sources: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class DataFetch:
    """共享取数任务只承载当前操作与参数，可信上下文另行注入。"""

    operation: DataOperation
    connection: ConnectionSnapshot
    parameters: JsonObject
    snapshot_key: str
    fixed_operation: JsonObject
    fixed_connection: JsonObject
    bundle_digest: str
    operation_ref: str


@dataclass(frozen=True, kw_only=True)
class ListFetch:
    """固定查询契约与规范输入；实时成员修订只进入证据，不进入快照键。"""

    binding: PolicyListBinding
    fixed_binding: JsonObject
    parameters: JsonObject
    snapshot_key: str


class PolicyRunner:
    """复用连接器/引擎，所有运行局部状态隔离；不自行发布策略或提交终态。"""

    def __init__(
        self,
        connectors: ConnectorRegistry | None = None,
        executor: RuleExecutor | None = None,
        options: RunnerOptions | None = None,
        *,
        expressions: ExpressionEvaluator | None = None,
        metrics: MetricsRecorder | None = None,
        list_lookup: ListLookup | None = None,
        llm_executor: LlmNodeExecutor | None = None,
        workflow_executor: LlmNodeExecutor | None = None,
    ) -> None:
        self._metrics = metrics if metrics is not None else NullMetrics()
        self._connectors = connectors or ConnectorRegistry()
        default_engine = EmbeddedZenExecutor()
        self._executor: RuleExecutor = executor or default_engine
        self._expressions: ExpressionEvaluator = expressions or default_engine
        self._options = options or RunnerOptions()
        self._list_lookup = list_lookup
        self._llm_executor = llm_executor
        self._workflow_executor = workflow_executor
        if self._options.max_concurrency < 1:
            raise ValueError("运行并发上限必须为正数")

    async def evaluate(
        self,
        plan: PreparedPlan,
        inputs: JsonObject,
        context: ExecutionContext,
        snapshots: SnapshotStore,
    ) -> EvaluationOutcome:
        """同一 run 重试复用快照；SnapshotStore 负责租约 fencing，终态提交由 RunService 负责。"""
        bundle = plan.bundle
        snapshot = plan.snapshot
        try:
            if len(canonical_json(inputs).encode()) > self._options.max_input_bytes:
                raise DomainError("INPUT_TOO_LARGE", "评估输入超过大小限制")
            validate_value(inputs, bundle.input_schema)
        except DomainError as error:
            raise ClassifiedExecutionError(error, FailureOrigin.INPUT) from error
        nodes = {node.id: node for node in bundle.graph.nodes}
        results: dict[str, NodeResult] = {}
        control = PolicyControlState(plan.control_flow)
        shared: dict[str, asyncio.Task[DataEnvelope]] = {}
        shared_lists: dict[str, asyncio.Task[ListLookupSnapshot]] = {}
        semaphore = asyncio.Semaphore(self._options.max_concurrency)

        async def execute(node: PolicyNode, blocked: NodeResult | None = None) -> None:
            started = time.monotonic()
            workflow_input: JsonObject | None = None
            result = blocked or NodeResult()
            consumed_sources = result.consumed_sources
            control_evidence = result.control_flow
            try:
                if blocked is not None:
                    return
                async with semaphore:
                    remaining_seconds(context)
                    inherited = node.config.inherit_input_from
                    if inherited is not None:
                        bindings = {}
                        consumed_sources = (inherited,)
                        previous = self._upstream_result(results, inherited)
                        bound = dict(previous.value)
                    else:
                        bindings = control.bindings(node)
                        consumed_sources = tuple(
                            binding.split(".")[1]
                            for binding in bindings.values()
                            if binding.startswith("nodes.")
                        )
                        bound = self._bindings(bindings, inputs, results)
                    if node.kind in {NodeKind.TOOL, NodeKind.AGENT, NodeKind.POLICY, NodeKind.KNOWLEDGE}:
                        workflow_input = bound
                    input_schema = node.config.input_schema
                    if node.kind == NodeKind.LIST_LOOKUP:
                        input_schema = list_input_schema(
                            bundle.list_bindings[node.config.list_ref or ""]
                        )
                    self._validate_bound_input(bindings, bound, input_schema)
                    if node.config.when is not None and not await self._expressions.condition(
                        node.config.when, bound
                    ):
                        result.status = QualityStatus.SKIPPED
                    elif node.kind == NodeKind.BRANCH and node.config.branch is not None:
                        selected_case = node.config.branch.default_case.id
                        for case in node.config.branch.cases:
                            if await self._expressions.condition(case.condition, bound):
                                selected_case = case.id
                                break
                        control.select(node.id, selected_case)
                        result.value = bound
                        control_evidence = {"branch_id": node.id, "selected_case": selected_case}
                    elif node.kind == NodeKind.MERGE and node.config.merge is not None:
                        result.value = bound
                        control_evidence = {
                            "branch_id": node.config.merge.branch_ref,
                            "selected_case": control.selected(node.config.merge.branch_ref),
                        }
                    elif node.kind == NodeKind.DATA:
                        operation = bundle.operations[node.config.operation_ref or ""]
                        bound = self._time_parameters(operation, bound, context)
                        self._validate_bound_input(bindings, bound, operation.input_schema)
                        connection = bundle.connections[operation.connection_ref]
                        key = "data:" + content_digest(
                            {
                                "operation": self._fixed_component(
                                    snapshot, "operations", node.config.operation_ref or ""
                                ),
                                "connection": self._fixed_component(
                                    snapshot, "connections", operation.connection_ref
                                ),
                                "parameters": bound,
                                "tenant_id": context.tenant_id,
                                "actor_id": context.actor_id,
                                "permissions": sorted(context.permissions),
                                "as_of_time": context.as_of_time.isoformat(),
                            }
                        )
                        if key not in shared:
                            shared[key] = asyncio.create_task(
                                self._data(
                                    DataFetch(
                                        operation=operation,
                                        connection=connection,
                                        parameters=bound,
                                        snapshot_key=key,
                                        fixed_operation=self._fixed_component(
                                            snapshot, "operations", node.config.operation_ref or ""
                                        ),
                                        fixed_connection=self._fixed_component(
                                            snapshot, "connections", operation.connection_ref
                                        ),
                                        bundle_digest=plan.bundle_digest,
                                        operation_ref=node.config.operation_ref or "",
                                    ),
                                    context,
                                    snapshots,
                                )
                            )
                        envelope = await shared[key]
                        result = NodeResult(
                            value=envelope.value,
                            status=envelope.status,
                            error_code=envelope.error_code,
                            evidence_key=key,
                            field_evidence=envelope.field_evidence,
                        )
                    elif node.kind == NodeKind.LIST_LOOKUP:
                        binding = bundle.list_bindings[node.config.list_ref or ""]
                        parameters = ListKeyCodec.validate(binding, bound, match_only=True)
                        fixed_binding = self._fixed_component(
                            snapshot, "list_bindings", node.config.list_ref or ""
                        )
                        key = "list:" + content_digest(
                            {
                                "binding": fixed_binding,
                                "input_digest": ListKeyCodec.digest(binding, parameters),
                                "tenant_id": context.tenant_id,
                                "actor_id": context.actor_id,
                                "permissions": sorted(context.permissions),
                                "as_of_time": context.as_of_time.isoformat(),
                            }
                        )
                        if key not in shared_lists:
                            shared_lists[key] = asyncio.create_task(
                                self._list(
                                    ListFetch(
                                        binding=binding,
                                        fixed_binding=fixed_binding,
                                        parameters=parameters,
                                        snapshot_key=key,
                                    ),
                                    context,
                                    snapshots,
                                )
                            )
                        fixed = await shared_lists[key]
                        result = NodeResult(
                            value=JSON_OBJECT_ADAPTER.validate_python(
                                fixed.result.model_dump(mode="json")
                            ),
                            evidence_key=key,
                        )
                    elif node.kind in {NodeKind.TOOL, NodeKind.AGENT, NodeKind.POLICY, NodeKind.KNOWLEDGE}:
                        workflow_request = LlmNodeRequest(plan=plan, node=node, inputs=bound)
                        if self._options.replay:
                            from agent_platform.modules.workflows.execution import WorkflowExecution
                            executed = await WorkflowExecution.replay(workflow_request, snapshots)
                        elif self._workflow_executor is not None:
                            executed = await self._workflow_executor.evaluate(workflow_request, context, snapshots, replay=False)
                        else:
                            raise DomainError("WORKFLOW_UNAVAILABLE", "运行环境未装配 Workflow 执行器", 503)
                        result = NodeResult(value=executed.value, evidence_key=executed.evidence_key, workflow_input=bound)
                    elif node.kind == NodeKind.LLM:
                        request = LlmNodeRequest(plan=plan, node=node, inputs=bound)
                        if self._options.replay:
                            llm = await LlmEvidence.replay(request, context, snapshots)
                        elif self._llm_executor is not None:
                            llm = await self._llm_executor.evaluate(request, context, snapshots, replay=False)
                        else:
                            raise DomainError("LLM_UNAVAILABLE", "运行环境未装配模型节点执行器", 503)
                        result = NodeResult(value=llm.value, evidence_key=llm.evidence_key, llm_evidence=llm.evidence)
                    elif node.kind == NodeKind.RULESET:
                        rule = await self._executor.evaluate(
                            plan, node.config.rule_ref or "", bound, context
                        )
                        result.value, result.engine_trace = rule.value, rule.trace
                    elif node.kind in {NodeKind.FEATURE, NodeKind.AGGREGATE}:
                        result.value = await self._expressions.expressions(
                            node.config.expressions, bound
                        )
                        if node.kind == NodeKind.FEATURE:
                            sources = {
                                name: results[binding.split(".")[1]].field_evidence[
                                    binding.split(".")[2]
                                ]
                                for name, binding in node.bindings.items()
                            }
                            definitions = self._fixed_node_features(snapshot, node.id)
                            evaluated = FeatureContractEvaluator().evaluate(
                                FeatureEvaluationRequest(
                                    owner=FeatureOwner(
                                        kind="node",
                                        reference=node.id,
                                        bundle_digest=plan.bundle_digest,
                                        definitions=definitions,
                                    ),
                                    definitions=node.config.features,
                                    values=result.value,
                                    as_of=context.as_of_time,
                                    captured_at=datetime.now(UTC),
                                    sources=sources,
                                )
                            )
                            result.value, result.status = evaluated.value, evaluated.status
                            result.error_code, result.field_evidence = (
                                evaluated.error_code,
                                evaluated.evidence,
                            )
                    else:
                        result.value = bound
                    if result.status == QualityStatus.OK:
                        if (
                            len(canonical_json(result.value).encode())
                            > self._options.max_node_bytes
                        ):
                            raise DomainError("NODE_RESULT_TOO_LARGE", "节点结果超过大小限制")
                        output_schema = (
                            list_output_schema(bundle.list_bindings[node.config.list_ref or ""])
                            if node.kind == NodeKind.LIST_LOOKUP
                            else node.config.output_schema
                        )
                        if node.kind == NodeKind.LLM:
                            output_schema = llm_output_schema(node)
                        if node.kind == NodeKind.MERGE:
                            # 汇合是字段投影，所选请求来源的拒绝仍属于输入，不可被兜底掩盖。
                            self._validate_bound_input(bindings, result.value, output_schema)
                        else:
                            validate_value(result.value, output_schema)
            except asyncio.CancelledError:
                result = NodeResult(status=QualityStatus.ERROR, error_code="CANCELLED")
                raise
            except DomainError as error:
                result = NodeResult(
                    status=QualityStatus.ERROR,
                    error_code=error.code,
                    failure_origin=ExecutionErrorBoundary.in_node(error),
                    llm_evidence=error.evidence if isinstance(error, LlmExecutionError) else None,
                    evidence_key=error.evidence_key if isinstance(error, LlmExecutionError) else None,
                )
            except Exception:
                # 此处已经进入节点求值；SDK 未知异常只保存安全码，仍属计算失败。
                result = NodeResult(status=QualityStatus.ERROR, error_code="EXECUTION_ERROR")
            finally:
                result.consumed_sources = consumed_sources
                result.control_flow = control_evidence
                result.workflow_input = workflow_input
                result.elapsed_ms = round((time.monotonic() - started) * 1000, 3)
                labels = NodeLabels(
                    node_kind=MetricNodeKind(node.kind.value),
                    quality=NodeQuality(result.status.value),
                )
                self._metrics.observe(Observation(name=MetricName.NODE_QUALITY, labels=labels))
                self._metrics.observe(
                    Observation(
                        name=MetricName.NODE_SECONDS, labels=labels, value=result.elapsed_ms / 1000
                    )
                )
                for evidence in result.field_evidence.values():
                    self._metrics.observe(
                        Observation(
                            name=MetricName.FIELD_QUALITY,
                            labels=FieldLabels(
                                node_kind=MetricNodeKind(node.kind.value),
                                quality=NodeQuality(evidence.status),
                                degradation=Degradation.DEGRADED
                                if evidence.degraded
                                else Degradation.NORMAL,
                            ),
                        )
                    )
                results[node.id] = result

        dependencies = dict(plan.dependencies)
        completed = {node_id: asyncio.Event() for node_id in nodes}

        async def execute_ready(node_id: str) -> None:
            node = nodes[node_id]
            try:
                # 外层区域先决定是否激活，不能为了等待依赖而启动未选路径的输入读取。
                for gate in control.gates(node_id):
                    await completed[gate.branch_id].wait()
                    previous = results[gate.branch_id]
                    if previous.status != QualityStatus.OK:
                        await execute(
                            node,
                            NodeResult(
                                status=QualityStatus.ERROR,
                                error_code=ExecutionFailurePolicy.UPSTREAM_UNAVAILABLE,
                                failure_origin=previous.failure_origin,
                                consumed_sources=(gate.branch_id,),
                                control_flow={
                                    "branch_id": gate.branch_id,
                                    "reason": ControlReason.UNAVAILABLE.value,
                                },
                            ),
                        )
                        return
                    if control.selected(gate.branch_id) != gate.case_id:
                        await execute(
                            node,
                            NodeResult(
                                status=QualityStatus.SKIPPED,
                                control_flow={
                                    "branch_id": gate.branch_id,
                                    "selected_case": control.selected(gate.branch_id),
                                    "reason": ControlReason.NOT_SELECTED.value,
                                },
                            ),
                        )
                        return
                if node.config.merge is not None:
                    branch_id = node.config.merge.branch_ref
                    await completed[branch_id].wait()
                    previous = results[branch_id]
                    if previous.status != QualityStatus.OK:
                        await execute(
                            node,
                            NodeResult(
                                status=QualityStatus.ERROR,
                                error_code=ExecutionFailurePolicy.UPSTREAM_UNAVAILABLE,
                                failure_origin=previous.failure_origin,
                                consumed_sources=(branch_id,),
                                control_flow={
                                    "branch_id": branch_id,
                                    "reason": ControlReason.UNAVAILABLE.value,
                                },
                            ),
                        )
                        return
                for dependency in dependencies[node_id]:
                    if not control.inactive(dependency):
                        await completed[dependency].wait()
                await execute(node)
            finally:
                completed[node_id].set()

        try:
            async with asyncio.timeout(remaining_seconds(context)):
                # 依赖完成即入就绪队列，不让无关慢分支阻塞本分支；I/O 仍受信号量限额。
                async with asyncio.TaskGroup() as group:
                    for level in plan.levels:
                        for node_id in level:
                            group.create_task(execute_ready(node_id))
        except TimeoutError as error:
            # 已观察到的授权/证据拒绝优先于并行慢分支超时，不能被兜底掩盖。
            protected = next(
                (
                    result.failure_origin
                    for result in results.values()
                    if result.failure_origin not in {FailureOrigin.EXECUTION, FailureOrigin.TIMEOUT}
                ),
                FailureOrigin.TIMEOUT,
            )
            raise EvaluationError(
                "DEADLINE_EXCEEDED",
                "运行超过截止时间",
                self._trace(plan, results, bundle),
                origin=protected,
            ) from error
        except DomainError as error:
            raise EvaluationError(
                error.code,
                error.message,
                self._trace(plan, results, bundle),
                origin=ExecutionErrorBoundary.in_node(error),
            ) from error
        finally:
            for task in (*shared.values(), *shared_lists.values()):
                if not task.done():
                    task.cancel()
            if shared or shared_lists:
                await asyncio.gather(
                    *shared.values(), *shared_lists.values(), return_exceptions=True
                )
        trace = self._trace(plan, results, bundle)
        failure = self._required_failure(plan, results, bundle)
        if failure is not None:
            node_id, code = failure
            raise EvaluationError(
                code,
                f"必需节点依赖的根因 {node_id} 不可用",
                trace,
                origin=results[node_id].failure_origin,
            )
        output = results[plan.output_node]
        if output.status != QualityStatus.OK:
            raise EvaluationError("OUTPUT_UNAVAILABLE", "策略输出节点未产生有效结果", trace)
        try:
            validate_value(output.value, bundle.output_schema)
            remaining_seconds(context)
        except DomainError as error:
            raise EvaluationError(
                error.code, error.message, trace, origin=ExecutionErrorBoundary.in_node(error)
            ) from error
        return EvaluationOutcome(result=output.value, trace=trace, bundle_digest=plan.bundle_digest)

    @staticmethod
    def _fixed_component(snapshot: JsonObject, section: str, reference: str) -> JsonObject:
        """证据键使用原始已发布组件；新增兼容默认值不能让回放重新取数。"""
        components = snapshot.get(section)
        component = components.get(reference) if isinstance(components, dict) else None
        if not isinstance(component, dict):
            raise DomainError("INVALID_FIXED_COMPONENT", "固定策略组件不可用")
        return component

    @staticmethod
    def _required_failure(
        plan: PreparedPlan, results: dict[str, NodeResult], bundle: PolicyBundle
    ) -> tuple[str, str] | None:
        """按实际失败绑定追溯根因，声明顺序和并发完成先后不影响重试判断。

        必需节点失败即使未进入输出也必须阻止成功；可选节点只有被失败的必需
        后继消费时才影响终态。传播错误沿绑定追溯，纯调度边不代表消费失败。
        多个独立根因中优先永久错误，再按节点 ID 稳定选择；完整证据仍保留在 trace。
        """
        nodes = {node.id: node for node in bundle.graph.nodes}
        roots: dict[str, set[str]] = {}
        required_roots: set[str] = set()
        failed_statuses = {QualityStatus.ERROR, QualityStatus.MISSING, QualityStatus.STALE}
        for level in plan.levels:
            for node_id in level:
                node, result = nodes[node_id], results[node_id]
                if result.status not in failed_statuses:
                    continue
                causes: set[str] = set()
                if result.error_code == ExecutionFailurePolicy.UPSTREAM_UNAVAILABLE:
                    for upstream_id in result.consumed_sources:
                        if results[upstream_id].status != QualityStatus.OK:
                            # 跳过的来源没有失败根因，保留当前传播错误，不能假装可重试。
                            causes.update(roots.get(upstream_id, {node_id}))
                roots[node_id] = causes or {node_id}
                required = (
                    bundle.operations[node.config.operation_ref or ""].quality.required
                    if node.kind == NodeKind.DATA
                    else node.config.quality.required
                )
                if required or node.kind in {NodeKind.BRANCH, NodeKind.MERGE}:
                    required_roots.update(roots[node_id])
        if not required_roots:
            return None
        failures = [
            (node_id, results[node_id].error_code or f"DATA_{results[node_id].status}")
            for node_id in required_roots
        ]
        return min(
            failures,
            key=lambda failure: (
                results[failure[0]].failure_origin
                in {FailureOrigin.EXECUTION, FailureOrigin.TIMEOUT},
                failure[1] in ExecutionFailurePolicy.RETRYABLE_CODES,
                failure[0],
            ),
        )

    @staticmethod
    def _validate_bound_input(
        bindings: dict[str, str], value: JsonObject, schema: JsonObject
    ) -> None:
        """请求绑定的输入拒绝不兜底；混合来源整体约束失败保守按输入拒绝处理。

        纯上游节点产生的派生输入违约仍属于执行错误，不把同一个 TYPE_MISMATCH
        一律当作用户输入问题。顶层未声明 Schema 时也不能绕过节点输入约束。
        """
        try:
            validate_value(value, schema)
        except DomainError as error:
            if any(binding.startswith("request.") for binding in bindings.values()):
                raise ClassifiedExecutionError(error, FailureOrigin.INPUT) from error
            raise

    @staticmethod
    def _upstream_result(results: dict[str, NodeResult], node_id: str) -> NodeResult:
        previous = results[node_id]
        if previous.status != QualityStatus.OK:
            raise DomainError(ExecutionFailurePolicy.UPSTREAM_UNAVAILABLE, "上游数据不可用")
        return previous

    @classmethod
    def _bindings(
        cls, bindings: dict[str, str], inputs: JsonObject, results: dict[str, NodeResult]
    ) -> JsonObject:
        """当前契约拒绝缺失或不可用的上游，不将旧可选节点隐式降级为null。"""
        bound: JsonObject = {}
        for name, binding in bindings.items():
            source, _, path = binding.partition(".")
            if source == "request":
                try:
                    bound[name] = read_path(inputs, path)
                except DomainError as error:
                    raise ClassifiedExecutionError(error, FailureOrigin.INPUT) from error
                continue
            node_id, _, value_path = path.partition(".")
            previous = cls._upstream_result(results, node_id)
            bound[name] = read_path(previous.value, value_path)
        return bound

    async def _data(
        self, request: DataFetch, context: ExecutionContext, snapshots: SnapshotStore
    ) -> DataEnvelope:
        existing = await self._read_snapshot(snapshots, request.snapshot_key)
        if existing is not None:
            return self._validated_envelope(request, context, existing)
        if self._options.replay:
            raise DomainError("SNAPSHOT_MISSING", "回放缺少原始数据快照，禁止重新取数")
        operation = request.operation
        response = await self._connectors.get(request.connection.kind).fetch(
            FetchRequest(
                connection=request.connection,
                operation=operation,
                parameters=request.parameters,
            ),
            context,
        )
        envelope = self._feature_envelope(request, context, response.value, response.truncated)
        stored = await self._write_snapshot(
            snapshots, request.snapshot_key, envelope.model_dump(mode="json")
        )
        if stored is None:
            stored = await self._read_snapshot(snapshots, request.snapshot_key)
        if stored is None:
            raise DomainError("SNAPSHOT_NOT_PERSISTED", "特征证据未持久化，拒绝消费")
        return self._validated_envelope(request, context, stored)

    @staticmethod
    async def _read_snapshot(snapshots: SnapshotStore, key: str) -> JsonObject | None:
        """持久证据读取/解码失败属于完整性拒绝，不能降级成可消费的业务结果。"""
        try:
            value = await snapshots.get(key)
            return JSON_OBJECT_ADAPTER.validate_python(value) if value is not None else None
        except DomainError as error:
            raise ClassifiedExecutionError(error, FailureOrigin.INTEGRITY) from error
        except Exception as error:
            raise ClassifiedExecutionError(
                DomainError("SNAPSHOT_READ_FAILED", "固定证据无法读取"), FailureOrigin.INTEGRITY
            ) from error

    @staticmethod
    async def _write_snapshot(snapshots: SnapshotStore, key: str, value: JsonObject) -> JsonObject | None:
        """证据提交失败不能当成普通来源错误兜底，也不推断原写入是否成功。"""
        try:
            stored = await snapshots.put(key, value)
            return JSON_OBJECT_ADAPTER.validate_python(stored) if stored is not None else None
        except DomainError as error:
            raise ClassifiedExecutionError(error, FailureOrigin.INTEGRITY) from error
        except Exception as error:
            raise ClassifiedExecutionError(
                DomainError("SNAPSHOT_WRITE_FAILED", "固定证据无法保存"), FailureOrigin.INTEGRITY
            ) from error

    @classmethod
    def _validated_envelope(
        cls, request: DataFetch, context: ExecutionContext, value: JsonObject
    ) -> DataEnvelope:
        """坏历史快照不能被普通节点异常收敛为可兜底错误。"""
        try:
            envelope = DataEnvelope.model_validate(value)
            cls._verify_feature_snapshot(request, context, envelope)
            return envelope
        except DomainError as error:
            raise ClassifiedExecutionError(error, FailureOrigin.INTEGRITY) from error
        except ValidationError as error:
            raise ClassifiedExecutionError(
                DomainError("FEATURE_EVIDENCE_MISMATCH", "固定特征证据结构无效"),
                FailureOrigin.INTEGRITY,
            ) from error

    async def _list(
        self, request: ListFetch, context: ExecutionContext, snapshots: SnapshotStore
    ) -> ListLookupSnapshot:
        """固定实际名单结果再消费；回放或已有证据不会访问当前名单和 Redis。"""
        existing = await self._read_snapshot(snapshots, request.snapshot_key)
        if existing is None:
            if self._options.replay:
                raise DomainError("SNAPSHOT_MISSING", "回放缺少原始名单快照，禁止查询当前名单")
            if self._list_lookup is None:
                raise DomainError("LIST_LOOKUP_UNAVAILABLE", "运行环境未装配名单查询服务", 503)
            actual = await self._list_lookup.lookup(request.binding, request.parameters, context)
            fixed = ListLookupSnapshot(
                snapshot_schema_version=1,
                tenant_id=context.tenant_id,
                binding_digest=content_digest(request.fixed_binding),
                input_digest=ListKeyCodec.digest(request.binding, request.parameters),
                as_of_time=context.as_of_time,
                result=actual,
            )
            self._verify_list_snapshot(request, context, fixed)
            await self._write_snapshot(
                snapshots, request.snapshot_key, fixed.model_dump(mode="json")
            )
            existing = await self._read_snapshot(snapshots, request.snapshot_key)
            if existing is None:
                raise DomainError("SNAPSHOT_NOT_PERSISTED", "名单证据未持久化，拒绝消费")
        try:
            fixed = ListLookupSnapshot.model_validate(existing)
        except ValidationError as error:
            raise DomainError(
                "LIST_EVIDENCE_MISMATCH", "固定名单证据结构无效，禁止重新查询"
            ) from error
        self._verify_list_snapshot(request, context, fixed)
        return fixed

    @staticmethod
    def _verify_list_snapshot(
        request: ListFetch, context: ExecutionContext, fixed: ListLookupSnapshot
    ) -> None:
        """身份、字段契约与输入精确对应；过期检查沿用实际查询时刻，不按回放时刻改写。"""
        result = fixed.result
        if (
            fixed.tenant_id != context.tenant_id
            or fixed.binding_digest != content_digest(request.fixed_binding)
            or fixed.input_digest != ListKeyCodec.digest(request.binding, request.parameters)
            or fixed.as_of_time != context.as_of_time
            or result.list_id != request.binding.list_id
            or result.list_kind != request.binding.kind
            or result.contract_digest != request.binding.contract_digest
            or result.query_digest != fixed.input_digest
            or result.matched != (result.entry_id is not None)
            or result.matched != (result.entry_revision is not None)
            or (
                result.matched
                and result.expires_at is not None
                and result.expires_at <= result.queried_at
            )
        ):
            raise DomainError(
                "LIST_EVIDENCE_MISMATCH", "固定名单证据与查询契约不匹配，禁止重新查询"
            )
        try:
            validate_value(
                JSON_OBJECT_ADAPTER.validate_python(result.model_dump(mode="json")),
                list_output_schema(request.binding),
            )
        except DomainError as error:
            raise ClassifiedExecutionError(error, FailureOrigin.INTEGRITY) from error

    @staticmethod
    def _fixed_node_features(snapshot: JsonObject, node_id: str) -> JsonObject:
        """只读取已固定节点声明；结构缺失是契约错误，不能用断言掩盖。"""
        graph = snapshot.get("graph")
        nodes = graph.get("nodes") if isinstance(graph, dict) else None
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, dict) and node.get("id") == node_id:
                    config = node.get("config")
                    definitions = config.get("features") if isinstance(config, dict) else None
                    if isinstance(definitions, dict):
                        return definitions
        raise DomainError("FEATURE_DECLARATION_MISSING", "固定节点缺少特征声明")

    @staticmethod
    def _time_parameters(
        operation: DataOperation, parameters: JsonObject, context: ExecutionContext
    ) -> JsonObject:
        """可信时间进入实际源请求与共享键，不能被请求绑定覆盖。"""
        result = parameters.copy()
        for name, parameter in operation.time_parameters.items():
            if name in result:
                raise DomainError("FEATURE_TIME_PARAMETER_CONFLICT", "时间参数被普通输入覆盖")
            start, end = window_bounds(operation.features[parameter.feature], context.as_of_time)
            value = (
                context.as_of_time
                if parameter.value == "as_of_time"
                else start
                if parameter.value == "window_start"
                else end
            )
            if value is None:
                raise DomainError("FEATURE_TIME_PARAMETER_INVALID", "窗口时间不可用")
            result[name] = value.isoformat()
        return result

    @staticmethod
    def _feature_envelope(
        request: DataFetch, context: ExecutionContext, raw: JsonObject, truncated: bool
    ) -> DataEnvelope:
        """逐字段来源证据固定后才交付下游，截断和缺失不伪装成功值。"""
        definitions = request.fixed_operation.get("features")
        if not isinstance(definitions, dict):
            raise DomainError("FEATURE_DECLARATION_MISSING", "固定包缺少特征定义")
        captured = datetime.now(UTC)
        evaluated = FeatureContractEvaluator().evaluate(
            FeatureEvaluationRequest(
                owner=FeatureOwner(
                    kind="operation",
                    reference=request.operation_ref,
                    bundle_digest=request.bundle_digest,
                    definitions=definitions,
                ),
                definitions=request.operation.features,
                values={},
                as_of=context.as_of_time,
                captured_at=captured,
                raw_response=raw,
                output_paths=request.operation.outputs,
                truncated=truncated,
            )
        )
        return DataEnvelope(
            value=evaluated.value,
            status=evaluated.status,
            error_code=evaluated.error_code,
            operation_revision=request.operation.revision,
            connection_revision=request.connection.revision,
            input_digest=content_digest(request.parameters),
            captured_at=captured,
            as_of_time=context.as_of_time,
            truncated=truncated,
            evidence_schema_version=2,
            operation_digest=content_digest(request.fixed_operation),
            connection_digest=content_digest(request.fixed_connection),
            field_evidence=evaluated.evidence,
        )

    @staticmethod
    def _verify_feature_snapshot(
        request: DataFetch, context: ExecutionContext, envelope: DataEnvelope
    ) -> None:
        """复用以组件/参数/契约匹配为准，保留来源包摘要，允许仅改规则的候选回放。"""
        definitions = request.fixed_operation.get("features")
        valid = (
            envelope.evidence_schema_version == 2
            and envelope.operation_digest == content_digest(request.fixed_operation)
            and envelope.connection_digest == content_digest(request.fixed_connection)
            and envelope.input_digest == content_digest(request.parameters)
            and envelope.as_of_time == context.as_of_time
            and envelope.operation_revision == request.operation.revision
            and envelope.connection_revision == request.connection.revision
            and set(envelope.field_evidence) == set(request.operation.features)
            and isinstance(definitions, dict)
        )
        if not valid or not isinstance(definitions, dict):
            raise DomainError("FEATURE_EVIDENCE_MISMATCH", "固定特征证据不匹配，禁止重新采集")
        for name, definition in request.operation.features.items():
            item = envelope.field_evidence[name]
            if (
                item.definition_ref.owner_kind != "operation"
                or item.definition_ref.owner_ref != request.operation_ref
                or item.definition_ref.feature_name != name
                or item.definition_ref.contract_digest != content_digest(definitions[name])
                or item.value_schema_digest != content_digest(feature_schema(definition))
                or item.unit != definition.unit
                or item.temporal_kind != definition.temporal.kind
                or item.as_of_time != context.as_of_time
                or item.captured_at != envelope.captured_at
            ):
                raise DomainError("FEATURE_EVIDENCE_MISMATCH", "字段契约证据不匹配，禁止重新采集")

    @staticmethod
    def _trace(plan: PreparedPlan, results: dict[str, NodeResult], bundle: PolicyBundle) -> list[JsonObject]:
        node_kinds = {node.id: node.kind.value for node in bundle.graph.nodes}
        return [
            {
                **(
                    {"control_flow": result.control_flow} if result.control_flow is not None else {}
                ),
                **({"llm_evidence": result.llm_evidence} if result.llm_evidence is not None else {}),
                **({"input": result.workflow_input, "node_kind": node_kinds[node_id]} if result.workflow_input is not None else {}),
                "node_id": node_id,
                "status": result.status.value,
                "output": result.value,
                "error_code": result.error_code,
                "evidence_key": result.evidence_key,
                "engine_trace": result.engine_trace,
                "elapsed_ms": result.elapsed_ms,
                "field_evidence": {
                    name: item.model_dump(mode="json")
                    for name, item in result.field_evidence.items()
                },
            }
            for level in plan.levels
            for node_id in level
            if (result := results.get(node_id)) is not None
        ]
