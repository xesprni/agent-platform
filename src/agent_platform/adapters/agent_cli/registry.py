"""预设注册表。命令只由固定参数和受限模型名组成，提示词统一从标准输入读取。"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import TypeAdapter

from agent_platform.adapters.agent_cli.china_protocols import (
    CODEBUDDY_TOOLS,
    CODEBUDDY_VERSIONS,
    KIMI_VERSIONS,
    QWEN_DISABLED_COMMANDS,
    QWEN_VERSIONS,
    codebuddy_text,
    kimi_text,
    qwen_text,
)
from agent_platform.adapters.agent_cli.device_bridge import KimiProtocol
from agent_platform.modules.agent_cli.contracts import AuthMode, CliDeployment, CliId, CliRelease
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

_OBJECT: Final = TypeAdapter(JsonObject)


def _text(output: str, _version: str | None) -> str:
    return output


def _gemini(output: str, _version: str | None) -> str:
    response = _OBJECT.validate_json(output)
    text = response.get("response")
    stats = response.get("stats")
    tools = stats.get("tools") if isinstance(stats, dict) else None
    # 只信任明确报告零调用的版本，统计缺失、类型错误及矛盾记录全部拒绝。
    if not isinstance(tools, dict) or tools.get("byName") != {}:
        raise ValueError
    for name in ("totalCalls", "totalSuccess", "totalFail", "totalDurationMs"):
        count = tools.get(name, None if name == "totalCalls" else 0)
        if type(count) is not int or count != 0:
            raise ValueError
    decisions = tools.get("totalDecisions", {})
    if not isinstance(decisions, dict) or any(
        type(count) is not int or count != 0 for count in decisions.values()
    ):
        raise ValueError
    if response.get("error") or not isinstance(text, str):
        raise ValueError
    return text


def _opencode(output: str, _version: str | None) -> str:
    """只取 JSON 行里的最终文本，丢弃日志、思考、工具参数及会话标识。"""
    texts = []
    for line in output.splitlines():
        if not line.strip():
            continue
        event = _OBJECT.validate_json(line)
        if event.get("type") in {"error", "tool_use"}:
            raise ValueError
        part = event.get("part")
        if event.get("type") == "text" and isinstance(part, dict):
            value = part.get("text")
            if isinstance(value, str):
                texts.append(value)
    return "".join(texts)


@dataclass(frozen=True, kw_only=True)
class CliAdapter:
    """封装固定入口、模型参数与回复协议。未实现推理的适配器只有版本探测能力。"""

    cli: CliId
    name: str
    binary: str
    region: Literal["国际", "中国大陆"] = "国际"
    supported_versions: tuple[str, ...] = ()
    command_expansion: bool = False
    device_model: str | None = None
    device_arguments: tuple[str, ...] = ()
    default_model: str | None = None
    key_name: str | None = None
    model_hint: str | None = None
    device_login: tuple[str, ...] = ()
    login_hint: str = "当前只提供离线版本探测。"
    arguments: tuple[str, ...] = ()
    environment: tuple[str, ...] = ()
    parse: Callable[[str, str | None], str] = _text
    banners: tuple[str, ...] = ("{}",)

    @property
    def auth_modes(self) -> list[AuthMode]:
        """协议能力与节点是否装有已批准镜像分开。"""
        if not self.key_name or not self.arguments:
            return []
        return [AuthMode.KEY, AuthMode.DEVICE] if self.device_login else [AuthMode.KEY]

    def version_outputs(self, version: str) -> tuple[str, ...]:
        """严格匹配适配器自身输出，拒绝其他程序、附加日志和同名异版。"""
        return tuple(banner.format(version) for banner in self.banners)

    @property
    def executable(self) -> str:
        """仅使用镜像内约定的绝对路径，禁止 PATH 搜索或接受配置覆盖。"""
        return f"/usr/local/bin/{self.binary}"

    def reply(self, output: str, key: str, version: str | None = None) -> str:
        """运行时传入已验版本以比对自报版本。协议错误和疑似凭据回显不进入业务事件。"""
        try:
            text = self.parse(output, version).strip()
            if text and key not in text:
                return text
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
        raise DomainError("CLI_RESPONSE", "CLI 回复异常，请核对输出格式和模型权限", 502)


BUILTINS: Final = (
    CliAdapter(
        cli=CliId.CLAUDE,
        banners=("{}", "{} (Claude Code)"),
        name="Claude Code",
        binary="claude",
        login_hint="Claude.ai 订阅凭据不可由第三方托管，请使用自己的 Anthropic API Key。",
        default_model="sonnet",
        key_name="ANTHROPIC_API_KEY",
        arguments=(
            "-p",
            "--bare",
            "--tools",
            "",
            "--no-session-persistence",
            "--max-turns",
            "1",
            "--output-format",
            "text",
            "--model",
            "{}",
        ),
        environment=("DISABLE_AUTOUPDATER=1",),
    ),
    CliAdapter(
        cli=CliId.CODEX,
        banners=("codex-cli {}",),
        name="Codex",
        binary="codex",
        device_login=("login", "--device-auth", "-c", 'cli_auth_credentials_store="file"'),
        login_hint="使用本人 ChatGPT 账号，须开启设备码登录。仅授权自己刚发起的请求，切勿转发设备码。",
        default_model="gpt-5.4",
        key_name="CODEX_API_KEY",
        arguments=(
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--sandbox",
            "read-only",
            "--disable",
            "shell_tool",
            "--disable",
            "unified_exec",
            "--no-subagents",
            "--web-search",
            "disabled",
            "--model",
            "{}",
            "-",
        ),
    ),
    CliAdapter(
        cli=CliId.GEMINI,
        name="Gemini CLI",
        binary="gemini",
        command_expansion=True,
        login_hint="无头执行使用 Gemini API Key，不接收 Google 浏览器回调。",
        default_model="gemini-2.5-flash",
        key_name="GEMINI_API_KEY",
        # 仅信任本次独占的空白 /tmp，0.74.1 无头模式否则在读取消息前退出 55。
        # 镜像仍必须通过系统策略、MCP 禁用和零工具调用校验。
        environment=(
            "GEMINI_CLI_SYSTEM_SETTINGS_PATH=/etc/gemini-cli/settings.json",
            "GEMINI_CLI_TRUST_WORKSPACE=true",
        ),
        arguments=("--output-format", "json", "--model", "{}"),
        parse=_gemini,
    ),
    CliAdapter(
        cli=CliId.OPENCODE,
        banners=("{}", "opencode v{}"),
        name="OpenCode",
        binary="opencode",
        login_hint="使用 OpenAI API Key，不导入 OpenCode 本地凭据库。",
        default_model="gpt-5.4",
        key_name="OPENAI_API_KEY",
        model_hint="使用 OpenAI 提供商，只填模型 ID。",
        # 固定会话标题，避免 OpenCode 另发一次自动命名请求。
        arguments=(
            "run",
            "--standalone",
            "--format",
            "json",
            "--model",
            "openai/{}",
            "--title",
            "Agent",
        ),
        environment=(
            'OPENCODE_CONFIG_CONTENT={"permission":"deny","autoupdate":false}',
            "OPENCODE_DISABLE_MODELS_FETCH=true",
        ),
        parse=_opencode,
    ),
    CliAdapter(cli=CliId.CURSOR, name="Cursor CLI", binary="cursor-agent"),
    CliAdapter(cli=CliId.AIDER, banners=("aider {}", "{}"), name="Aider", binary="aider"),
    CliAdapter(
        cli=CliId.QWEN,
        name="Qwen Code",
        binary="qwen",
        region="中国大陆",
        supported_versions=QWEN_VERSIONS,
        command_expansion=True,
        default_model="qwen3-coder-plus",
        key_name="OPENAI_API_KEY",
        model_hint="使用北京百炼 DashScope 的 OpenAI 兼容接口，填写已开通的模型 ID。",
        login_hint="使用百炼标准 API Key。Qwen 订阅需交互登录，官方建议无头环境使用密钥。",
        arguments=(
            "--auth-type",
            "openai",
            "--approval-mode",
            "default",
            "--disabled-slash-commands",
            ",".join(QWEN_DISABLED_COMMANDS),
            "--allowed-mcp-server-names",
            "Disabled",
            "--output-format",
            "json",
            "--max-session-turns",
            "1",
            "--model",
            "{}",
            "--core-tools",
            "NoTools",
        ),
        environment=(
            "QWEN_CODE_SYSTEM_SETTINGS_PATH=/etc/agent-qwen/settings.json",
            "OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        parse=qwen_text,
    ),
    CliAdapter(
        cli=CliId.KIMI,
        name="Kimi Code CLI",
        binary="kimi",
        region="中国大陆",
        supported_versions=KIMI_VERSIONS,
        command_expansion=True,
        default_model=KimiProtocol.MODEL,
        key_name="KIMI_MODEL_API_KEY",
        model_hint="密钥使用 Moonshot 中国站模型 ID。本人设备码仅支持 kimi-k3，对应订阅的 kimi-code/k3。",
        login_hint="密钥仅用 Moonshot 开放平台 Key，不接受 Kimi Code 会员 Key。设备码限获准的本人编程用途，禁止共享或转售。",
        device_login=("login", "--region", "mainland-cn"),
        device_model=KimiProtocol.MODEL,
        arguments=(
            "--prompt",
            "--stdin",
            "--output-format",
            "stream-json",
            "--agent-file",
            "/etc/agent-kimi/answer.md",
        ),
        device_arguments=("--model", "kimi-code/k3"),
        environment=("KIMI_MODEL_NAME={}", "KIMI_MODEL_BASE_URL=https://api.moonshot.cn/v1"),
        parse=kimi_text,
    ),
    CliAdapter(
        cli=CliId.CODEBUDDY,
        name="腾讯 CodeBuddy Code",
        binary="codebuddy",
        region="中国大陆",
        supported_versions=CODEBUDDY_VERSIONS,
        command_expansion=True,
        default_model="hy4",
        key_name="CODEBUDDY_API_KEY",
        model_hint="中国版 CodeBuddy 自有模型 ID，须具备对应模型权限。",
        login_hint="仅支持中国版独立 API Key。不导入个人令牌、企业 OAuth 或交互登录缓存。",
        arguments=(
            "-p",
            "--verbose",
            "--output-format",
            "stream-json",
            "--model",
            "{}",
            "--tools",
            "",
            "--disallowedTools",
            ",".join(CODEBUDDY_TOOLS),
            "--strict-mcp-config",
            "--mcp-config",
            '{{"mcpServers":{{}}}}',
            "--max-turns",
            "1",
            "--no-session-persistence",
        ),
        environment=("CODEBUDDY_INTERNET_ENVIRONMENT=internal",),
        parse=codebuddy_text,
    ),
    CliAdapter(
        cli=CliId.IFLOW,
        name="心流 iFlow CLI",
        binary="iflow",
        region="中国大陆",
        supported_versions=("0.5.19",),
        login_hint="2026 年 4 月 17 日官方聚合服务已关闭。自定义模型缺少可核验的无工具协议。",
    ),
    CliAdapter(
        cli=CliId.TRAE,
        name="TRAE CLI",
        binary="traecli",
        region="中国大陆",
        supported_versions=("0.225.0",),
        banners=("traecli {}\ninstallation: public",),
        login_hint="官方 exec 支持 JSONL，尚未确认禁用全部工具与 MCP 的机制。不接收企业 PAT。",
    ),
)


class CliRegistry:
    """装配时注册策略，重复标识直接失败。新增适配器不改运行或页面分派。"""

    def __init__(self, adapters: Iterable[CliAdapter] = BUILTINS) -> None:
        self._entries: dict[CliId, CliAdapter] = {}
        for adapter in adapters:
            if adapter.cli in self._entries:
                raise ValueError("重复的 CLI 标识")
            self._entries[adapter.cli] = adapter

    def all(self) -> tuple[CliAdapter, ...]:
        """返回展示顺序稳定的受控预设。"""
        return tuple(self._entries.values())

    def get(self, cli: CliId) -> CliAdapter | None:
        """只读能力查询允许返回探测项。执行入口必须改用 require。"""
        return self._entries.get(cli)

    def device_available(
        self, deployment: CliDeployment, cli: CliId, release: CliRelease, model: str | None
    ) -> bool:
        """目录可省略模型，实际登录、换证和升级须用绑定模型复核能力及双重审批。"""
        adapter = self.get(cli)
        return (
            deployment.device_approved(cli, release)
            and adapter is not None
            and bool(adapter.device_login)
            and (not adapter.supported_versions or release.version in adapter.supported_versions)
            and (not adapter.device_model or model is None or adapter.device_model == model)
        )

    def require(self, cli: CliId) -> CliAdapter:
        """只读探测项不能经由手工请求升级为执行能力。"""
        adapter = self.get(cli)
        if not adapter or not adapter.key_name or not adapter.arguments:
            raise DomainError("CLI_UNSUPPORTED", "该 CLI 仅支持安装探测", 422)
        return adapter
