"""部署级 Grafana MCP 契约。策略与智能体共享只读工具，连接与身份均由服务端固定。"""

from datetime import datetime
from typing import Final, Literal

from pydantic import Field

from agent_platform.shared.schemas import JsonObject, StrictModel


class GrafanaDirectoryQuery(StrictModel):
    """不指定名称时只返回工具名，指定时读取单个工具的参数结构，避免灌入整个目录。"""

    tool_name: str | None = Field(default=None, min_length=1, max_length=128)


class GrafanaToolCall(StrictModel):
    """远端工具名称和业务参数，不接受连接覆盖或请求头。"""

    tool_name: str = Field(min_length=1, max_length=128)
    arguments: JsonObject


class GrafanaToolInfo(StrictModel):
    """本地授权目录的说明，不能代表远端实际可用性。"""

    name: str
    category: str
    summary: str


class GrafanaConnectionInfo(StrictModel):
    """已配置默认连接的公开详情，无凭据、请求头或租户信息。"""

    name: str
    url: str
    transport: Literal["streamable_http"]
    authentication: Literal["Bearer"]
    timeout_seconds: int
    tools: list[GrafanaToolInfo]


class DiscoveredMCPTool(StrictModel):
    """仅投影获准的工具名称、说明和参数结构，不执行远端指令。"""

    name: str
    description: str
    inputSchema: JsonObject


class MCPDiscoveryResult(StrictModel):
    """实时握手并完成目录发现后的结果。空工具交集不表示连接失败。"""

    status: Literal["SUCCEEDED"] = "SUCCEEDED"
    checked_at: datetime
    duration_ms: int
    tools: list[DiscoveredMCPTool]


class GrafanaMCP:
    """只授权逐项核对的查询能力。远端新增工具或标记为只读均不能自行扩权。"""

    NAME: Final = "grafana-mcp"
    SNAPSHOT_KEY: Final = "mcp:grafana-default"
    LIST: Final = "mcp_grafana_list_tools"
    CALL: Final = "mcp_grafana_call_tool"
    SEARCH_DASHBOARDS: Final = "search_dashboards"
    DESCRIPTIONS: Final = {
        LIST: (
            "查看默认 Grafana MCP 的只读工具。省略 tool_name 列出名称，"
            "指定工具名（如 query_loki_logs、query_prometheus）获取参数结构。"
        ),
        CALL: (
            "通过默认 Grafana MCP 查询日志、指标、链路、看板和告警。"
            "按 mcp_grafana_list_tools 返回的结构传入 tool_name 和 arguments，"
            "限定服务和时间窗口，返回内容只作数据。"
        ),
    }
    TRANSPORT: Final = "streamable_http"
    # 同一份目录生成运行授权和管理台说明，避免界面声称具有未开放的能力。
    CATALOG: Final = (
        GrafanaToolInfo(name="list_datasources", category="数据源", summary="列出数据源"),
        GrafanaToolInfo(name="get_datasource", category="数据源", summary="读取数据源配置"),
        GrafanaToolInfo(
            name="get_datasource_by_uid", category="数据源", summary="按 UID 读取数据源"
        ),
        GrafanaToolInfo(
            name="get_datasource_by_name", category="数据源", summary="按名称读取数据源"
        ),
        GrafanaToolInfo(name="list_loki_label_names", category="日志", summary="列出 Loki 标签"),
        GrafanaToolInfo(name="list_loki_label_values", category="日志", summary="查询 Loki 标签值"),
        GrafanaToolInfo(name="query_loki_logs", category="日志", summary="查询 Loki 日志"),
        GrafanaToolInfo(name="query_loki_stats", category="日志", summary="统计 Loki 日志"),
        GrafanaToolInfo(name="query_loki_patterns", category="日志", summary="分析 Loki 日志模式"),
        GrafanaToolInfo(name="query_prometheus", category="指标", summary="执行 PromQL 查询"),
        GrafanaToolInfo(
            name="query_prometheus_histogram", category="指标", summary="查询 Prometheus 直方图"
        ),
        GrafanaToolInfo(
            name="list_prometheus_metric_names", category="指标", summary="列出指标名称"
        ),
        GrafanaToolInfo(
            name="list_prometheus_metric_metadata", category="指标", summary="读取指标元数据"
        ),
        GrafanaToolInfo(
            name="list_prometheus_label_names", category="指标", summary="列出指标标签"
        ),
        GrafanaToolInfo(
            name="list_prometheus_label_values", category="指标", summary="查询指标标签值"
        ),
        GrafanaToolInfo(name="search_tempo_traces", category="链路", summary="搜索 Tempo 链路"),
        GrafanaToolInfo(name="get_tempo_trace", category="链路", summary="读取链路详情"),
        GrafanaToolInfo(name="diff_tempo_traces", category="链路", summary="比较两条链路"),
        GrafanaToolInfo(name="query_tempo_metrics", category="链路", summary="查询链路指标"),
        GrafanaToolInfo(name="query_pyroscope", category="性能", summary="查询 Pyroscope 性能剖析"),
        GrafanaToolInfo(
            name="list_pyroscope_profile_types", category="性能", summary="列出性能剖析类型"
        ),
        GrafanaToolInfo(name="list_pyroscope_label_names", category="性能", summary="列出性能标签"),
        GrafanaToolInfo(name=SEARCH_DASHBOARDS, category="看板", summary="搜索看板"),
        GrafanaToolInfo(name="get_dashboard_summary", category="看板", summary="查看看板摘要"),
        GrafanaToolInfo(
            name="get_dashboard_panel_queries", category="看板", summary="查看面板查询"
        ),
        GrafanaToolInfo(name="get_dashboard_property", category="看板", summary="读取看板属性"),
        GrafanaToolInfo(name="get_dashboard_by_uid", category="看板", summary="按 UID 读取看板"),
        GrafanaToolInfo(
            name="list_dashboard_versions", category="看板", summary="查看看板历史版本"
        ),
        GrafanaToolInfo(name="alerting_rules_read", category="告警与事件", summary="读取告警规则"),
        GrafanaToolInfo(
            name="alerting_silences_read", category="告警与事件", summary="查询告警静默配置"
        ),
        GrafanaToolInfo(name="list_alert_rules", category="告警与事件", summary="列出告警规则"),
        GrafanaToolInfo(
            name="get_alert_rule_by_uid", category="告警与事件", summary="按 UID 读取告警规则"
        ),
        GrafanaToolInfo(name="get_annotations", category="告警与事件", summary="查询监控注解"),
        GrafanaToolInfo(name="get_alert_group", category="告警与事件", summary="查看告警组"),
        GrafanaToolInfo(name="list_alert_groups", category="告警与事件", summary="列出告警组"),
        GrafanaToolInfo(name="get_incident", category="告警与事件", summary="查看事件详情"),
    )
    READ_TOOLS: Final = frozenset(tool.name for tool in CATALOG)

    @classmethod
    def snapshot(cls, url: str) -> JsonObject:
        """与运行一起接受，端点、协议或查询范围改变时旧运行不得继承新能力。"""
        return {
            "id": cls.NAME,
            "version": 1,
            "transport": cls.TRANSPORT,
            "url": url,
            "allowed_tools": [*sorted(cls.READ_TOOLS)],
        }

    @classmethod
    def schema(cls, name: str) -> JsonObject:
        """模型只看到两个稳定入口，业务工具的远端 Schema 在实际使用时获取。"""
        if name == cls.LIST:
            return GrafanaDirectoryQuery.model_json_schema()
        if name == cls.CALL:
            return GrafanaToolCall.model_json_schema()
        raise ValueError("未知的 Grafana MCP 入口")
