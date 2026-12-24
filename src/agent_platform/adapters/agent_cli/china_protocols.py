"""大陆 CLI 已实测的单轮协议。先验形状与终态，再取文本。任何新事件须复核后放行。"""

import json
import re
from typing import Final, Never

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol

QWEN_VERSIONS: Final = ("0.30.9", "0.31.0")
# 2.10.2 会把 --stdin 当成提示词本身，退出成功也不能证明送达。
KIMI_VERSIONS: Final = ("2.11.0",)
CODEBUDDY_VERSIONS: Final = ("2.191.5", "2.191.6")

# 中国版 init 始终列出内建目录（即使 --tools ""）。同一清单再显式拒绝，出现新名称拒收。
CODEBUDDY_TOOLS: Final = tuple(
    (
        "Agent Read Write Edit Bash PowerShell Glob Grep EnterPlanMode ExitPlanMode TaskCreate "
        "TaskGet TaskUpdate TaskList WebFetch WebSearch TaskStop TaskOutput Skill SkillManage "
        "Component Mods AskUserQuestion AskUserForStructuredInput StructuredOutput Compact ToolSearch "
        "DeferExecuteTool SendMessage SendUserMessage TeamCreate TeamDelete NotebookEdit LSP ImageGen "
        "ViewImage LibraryUpload VideoGen AudioTranscribe Artifact ArtifactControl EnterWorktree "
        "LeaveWorktree CronCreate CronDelete CronList WeChatReply WeComReply WeComChannel "
        "PushNotification ReportFindings ComputerUse ListMcpResources ReadMcpResource WaitForMcpServers "
        "Workflow Monitor REPL A2AGetAgentCard A2ASendMessage A2AGetTask A2ACancelTask MessageColleague "
        "SpeakInChannel ChannelTasks CreateColleague CreateChannel ListColleagues ManageChannel "
        "DeleteColleague ManageColleague"
    ).split()
)

# 两个实测版本的静态目录一致。目录项即使无法调用也会被列出，禁止额外注册或替换。
QWEN_AGENTS: Final = tuple(
    ("general-purpose Explore statusline-setup review-agent claude-code codex ").split()
)
QWEN_DISABLED_COMMANDS: Final = tuple(
    (
        "advisor agent-delegation auth autofix-pr batch batch-api bug clear compress "
        "compress-fast config context coordinate curator dataviz diff docs doctor effort export "
        "extension-creator extensions goal goal-draft hooks import-config init insight language "
        "loop model output-style pr qc-helper review simplify stats status stuck summary tasks "
        "update workflow-authoring workflow-creator workflows zvec-grep-install "
    ).split()
)
CODEBUDDY_COMMANDS: Final = tuple(
    (
        "add-dir agents approve background bg branch btw clear new config autocompact context "
        "context-window cost doctor exit export feedback fork fork-bg gateway goal remote-control "
        "help hooks keybindings ide install-github-app login logout mcp memory migrate-installer "
        "model model:lite model:reasoning multitask delegate agent-mode permissions plan "
        "pr-comments release-notes rename resume review rewind sandbox skills status "
        "terminal-setup upgrade vim web tasks todos plugin reload-plugins plugin-validate theme "
        "output-style stats workflows effort deep-research simplify code-review verify copy debug "
        "tool-mode model:image-gen model:video-gen init compact _compact statusline "
        "security-review commit commit-push-pr insights "
    ).split()
)

type Record = dict[str, object]


def _invalid(_: str) -> Never:
    raise ValueError


def _load(raw: str) -> object:
    return json.loads(raw, object_pairs_hook=DeviceProtocol.unique, parse_constant=_invalid)


def _record(value: object, fields: str = "") -> Record:
    if not isinstance(value, dict) or (fields and set(value) != set(fields.split())):
        raise ValueError
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    value.encode("utf-8")
    return value


def _count(value: object, expected: int = 0) -> None:
    if type(value) is not int or value != expected:
        raise ValueError


def _only(items: object) -> Record:
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError
    return _record(items[0])


def _lines(raw: str, count: int) -> list[Record]:
    # 私有套接字保留 JSONL 的结束换行，仅移除一个行尾，不能忽略中间空行或额外事件。
    lines = raw.removesuffix("\n").split("\n")
    if len(lines) != count:
        raise ValueError
    return [_record(_load(line)) for line in lines]


def kimi_text(raw: str, version: str | None = None) -> str:
    """2.x 输出版本、唯一纯文本助手消息、恢复提示。拒绝 tool_calls、重试和中途截断。"""
    start, answer, end = _lines(raw, 3)
    _record(start, "role type version")
    _record(answer, "role content")
    _record(end, "role type session_id command content")
    session = _text(end["session_id"])
    command = f"kimi -r {session}"
    if (
        start["role"] != "meta"
        or start["type"] != "system.version"
        or start["version"] not in KIMI_VERSIONS
        or (version is not None and start["version"] != version)
        or answer["role"] != "assistant"
        or end["role"] != "meta"
        or end["type"] != "session.resume_hint"
        or not re.fullmatch(r"session_[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", session)
        or end["command"] != command
        or end["content"] != f"To resume this session: {command}"
    ):
        raise ValueError
    return _text(answer["content"])


def _answer(events: list[Record], assistant: Record, *, codebuddy: bool) -> str:
    """检查单一会话与终态，拒绝混入子代理、工具块或与最终结果不一致的内容。"""
    start, end = events[0], events[-1]
    session = _text(start["session_id"])
    fields = "id type role model content stop_reason usage"
    message = _record(assistant["message"], fields + (" stop_sequence" if codebuddy else ""))
    part = _record(_only(message["content"]), "type text")
    if (
        any(event["session_id"] != session for event in events)
        or start["type"] != "system"
        or start["subtype"] != "init"
        or start["mcp_servers"] != []
        or assistant["type"] != "assistant"
        or assistant["parent_tool_use_id"] is not None
        or message["role"] != "assistant"
        or message["type"] != "message"
        or message["model"] != _text(start["model"])
        or message["stop_reason"] is not None
        or part["type"] != "text"
        or end["type"] != "result"
        or end["subtype"] != "success"
        or end["is_error"] is not False
        or end["permission_denials"] != []
        or end["result"] != _text(part["text"])
    ):
        raise ValueError
    # 两款 CLI 均不得有供应商服务端工具。CodeBuddy 明示 null，Qwen 无此字段。
    fields = "input_tokens output_tokens cache_read_input_tokens "
    fields += (
        "cache_creation_input_tokens cache_creation server_tool_use service_tier"
        if codebuddy
        else "total_tokens"
    )
    for raw_usage in (message["usage"], end["usage"]):
        for key, value in _record(raw_usage, fields).items():
            if key.endswith("_tokens"):
                if type(value) is not int or value < 0:
                    raise ValueError
            elif value is not None:
                raise ValueError
    return _text(end["result"])


def qwen_text(raw: str, version: str | None = None) -> str:
    """Qwen JSON 为事件数组；必须同时证明注册表为空、零工具和零技能活动。"""
    result = _load(raw)
    if not isinstance(result, list) or len(result) != 3:
        raise ValueError
    events = [_record(event) for event in result]
    init, assistant, end = events
    common = "type uuid session_id "
    _record(
        init,
        common
        + "subtype cwd tools mcp_servers model permission_mode slash_commands qwen_code_version agents",
    )
    _record(assistant, common + "parent_tool_use_id message")
    _record(
        end,
        common
        + "subtype is_error terminal_reason duration_ms duration_api_ms num_turns result usage permission_denials stats",
    )
    if (
        init["qwen_code_version"] not in QWEN_VERSIONS
        or (version is not None and init["qwen_code_version"] != version)
        or init["tools"] != []
        or init["agents"] not in ([], list(QWEN_AGENTS))
        or init["slash_commands"] != []
        or init["permission_mode"] != "default"
        or end["terminal_reason"] != "completed"
    ):
        raise ValueError
    _count(end["num_turns"], 1)
    stats = _record(end["stats"], "models tools files skills billableOutputTokens generation")
    models = _record(stats["models"])
    model = _record(models[_text(init["model"])], "api tokens bySource")
    if len(models) != 1:
        raise ValueError
    main = _record(_record(model["bySource"], "main")["main"], "api tokens")
    for source in (main, model):
        api = _record(source["api"], "totalRequests totalErrors totalLatencyMs")
        _count(api["totalRequests"], 1)
        _count(api["totalErrors"])
    for kind in ("tools", "skills"):
        fields = "totalCalls totalSuccess totalFail byName"
        counts = _record(
            stats[kind], fields + (" totalDurationMs totalDecisions" if kind == "tools" else "")
        )
        if counts["byName"] != {}:
            raise ValueError
        for key in ("totalCalls", "totalSuccess", "totalFail"):
            _count(counts[key])
    tools = _record(stats["tools"])
    _count(tools["totalDurationMs"])
    for count in _record(tools["totalDecisions"], "accept reject modify auto_accept").values():
        _count(count)
    for count in _record(stats["files"], "totalLinesAdded totalLinesRemoved").values():
        _count(count)
    return _answer(events, assistant, codebuddy=False)


def _buddy_snapshot(event: Record, stage: Record) -> None:
    """只接受单一主模型阶段，异步工具、重试或附加模型均不在支持范围。"""
    meta = _record(
        event["_meta"],
        "codebuddy.ai/contextUsed codebuddy.ai/usageByCategory codebuddy.ai/sessionCost codebuddy.ai/finishReason codebuddy.ai/requestId codebuddy.ai/turnUsage traceparent baggage",
    )
    usage = _record(meta["codebuddy.ai/turnUsage"], "version scope kind requestId total stages")
    cost = _record(meta["codebuddy.ai/sessionCost"], "version scope sessionId members total")
    _count(usage["version"], 1)
    _count(cost["version"], 1)
    _count(_record(cost["total"], "credits hasCredits usage modelCalls")["modelCalls"], 1)
    member = _record(
        _only(cost["members"]), "name isTeamMember credits hasCredits usage modelCalls models"
    )
    _count(member["modelCalls"], 1)
    categories = _record(
        meta["codebuddy.ai/usageByCategory"], "systemPrompt conversation tools mcp skills version"
    )
    _count(categories["mcp"])
    _count(categories["skills"])
    if (
        meta["codebuddy.ai/finishReason"] != "stop"
        or usage["kind"] != "snapshot"
        or usage["scope"] != "turn"
        or usage["stages"] != [stage]
        or cost["scope"] != "session"
        or cost["sessionId"] != event["session_id"]
        or member["models"] != [stage["model"]]
        or member["name"] != "main"
        or member["isTeamMember"] is not False
    ):
        raise ValueError


def codebuddy_text(raw: str, _version: str | None = None) -> str:
    """仅 JSON 汇总会遗漏被拒工具后的重试，必须精确核对完整 stream-json。"""
    events = _lines(raw, 6)
    init, status, update, assistant, snapshot, end = events
    common = "type uuid session_id __timestamp "
    tracked = common + "_meta _requestId "
    _record(
        init,
        common
        + "subtype apiKeySource cwd tools mcp_servers model permissionMode slash_commands output_style",
    )
    _record(status, tracked + "subtype status")
    _record(update, tracked + "subtype _messageId")
    _record(assistant, tracked + "_messageId message parent_tool_use_id")
    _record(snapshot, tracked + "subtype")
    _record(
        end,
        tracked
        + "subtype is_error result duration_ms duration_api_ms num_turns total_cost_usd usage permission_denials modelUsage",
    )
    _record(status["_meta"], "traceparent baggage")
    _record(
        assistant["_meta"],
        "codebuddy.ai/conversationRequestId codebuddy.ai/modelRequestId codebuddy.ai/llmMessageId codebuddy.ai/messageId traceparent baggage",
    )
    meta = _record(
        update["_meta"],
        "codebuddy.ai/requestId codebuddy.ai/messageId codebuddy.ai/turnUsage traceparent baggage",
    )
    usage = _record(
        meta["codebuddy.ai/turnUsage"], "version scope kind requestId stage delta total"
    )
    _count(usage["version"], 1)
    stage = _record(usage["stage"], "id source messageId model usage")
    if (
        init["apiKeySource"] != "copilot.tencent.com"
        or init["permissionMode"] != "default"
        or init["tools"] != list(CODEBUDDY_TOOLS)
        or init["slash_commands"] not in ([], list(CODEBUDDY_COMMANDS))
        or set(_record(end["modelUsage"])) != {_text(init["model"])}
        or status["type"] != "system"
        or status["subtype"] != "status"
        or status["status"] is not None
        or any(
            event["type"] != "system" or event["subtype"] != "usage_update"
            for event in (update, snapshot)
        )
        or usage["kind"] != "stage"
        or usage["scope"] != "turn"
        or stage["source"] != "model"
        or stage["model"] != init["model"]
        or _record(assistant["message"])["stop_sequence"] is not None
        or stage["messageId"] != _record(assistant["message"])["id"]
    ):
        raise ValueError
    # 实测 num_turns 计输入与助手两条消息，另验主模型恰好一次调用。
    _count(end["num_turns"], 2)
    _buddy_snapshot(snapshot, stage)
    _buddy_snapshot(end, stage)
    return _answer(events, assistant, codebuddy=True)
