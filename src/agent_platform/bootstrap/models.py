"""显式注册业务 ORM，供统一建表、结构检查和集成测试使用；SDK 表独立 setup。"""


def load_models() -> None:
    """导入业务模型，使 Base.metadata 完整；新增业务模块在此登记。"""
    from agent_platform.adapters.delivery import target_model  # noqa: F401
    from agent_platform.adapters.kafka import models as kafka  # noqa: F401
    from agent_platform.modules.agents import models as agents  # noqa: F401
    from agent_platform.modules.agents import usage_models  # noqa: F401
    from agent_platform.modules.applications import models as applications  # noqa: F401
    from agent_platform.modules.audit import models as audit  # noqa: F401
    from agent_platform.modules.bots import models as bots  # noqa: F401
    from agent_platform.modules.changes import models as changes  # noqa: F401
    from agent_platform.modules.connections import (
        doris_models,  # noqa: F401
        execution_models,  # noqa: F401
    )
    from agent_platform.modules.connections import models as connections  # noqa: F401
    from agent_platform.modules.deliveries import destination_models  # noqa: F401
    from agent_platform.modules.deliveries import models as deliveries  # noqa: F401
    from agent_platform.modules.history import models as history  # noqa: F401
    from agent_platform.modules.identity import (
        access_models,  # noqa: F401
        session_models,  # noqa: F401
    )
    from agent_platform.modules.identity import models as identity  # noqa: F401
    from agent_platform.modules.kafka_triggers import models as kafka_triggers  # noqa: F401
    from agent_platform.modules.lists import models as lists  # noqa: F401
    from agent_platform.modules.policies import models as policies  # noqa: F401
    from agent_platform.modules.runs import models as runs  # noqa: F401
    from agent_platform.modules.schedules import models as schedules  # noqa: F401
    from agent_platform.modules.workflow_triggers import models as workflow_triggers  # noqa: F401
