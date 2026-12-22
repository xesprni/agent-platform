"""从 MySQL 固定运行用途推导资源配额，协议入口不得自行选择连接池用途。"""

from enum import StrEnum


class RunWorkload(StrEnum):
    """连接池资源用途；回放只读快照，不为 rule.replay 分配外部数据源池。"""

    RULE_ONLINE = "rule.online"
    AGENT_ANALYSIS = "agent.analysis"
    RULE_REPLAY = "rule.replay"

    @classmethod
    def resolve(cls, kind: str, mode: str) -> "RunWorkload":
        """Agent 本身和其模拟/回放子运行共用分析配额，其余普通执行保留线上配额。

        kind/mode 必须取自已接受的权威运行记录；业务 payload 中同名字段无效。
        普通回放单独标识用途，仍由 Runner 的 replay 模式禁止外部 I/O。
        """
        if kind == "AGENT" or mode in {"AGENT_SIMULATION", "AGENT_REPLAY"}:
            return cls.AGENT_ANALYSIS
        if kind == "REPLAY":
            return cls.RULE_REPLAY
        return cls.RULE_ONLINE
