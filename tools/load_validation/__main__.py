"""显式确认本机平台地址后运行有限场景；不接受任意URL、分布式模式或无限循环。"""

import argparse
import asyncio
import json

from tools.load_validation.config import LoadOptions, scenarios
from tools.load_validation.runner import LoadExperiment


def main() -> None:
    """参数验证失败在连接前退出；中断仍由实验finally关闭自有资源。"""
    parser = argparse.ArgumentParser(
        description="本机合成 embedded 负载；外部SQL源复用显式确认的本机MySQL实例独立池"
    )
    parser.add_argument("--platform-port", type=int, required=True)
    parser.add_argument("--platform-database", required=True)
    parser.add_argument("--matrix", choices=("delay", "rules"))
    for field in (
        "warmup",
        "measured",
        "concurrency",
        "delay_ms",
        "rulesets",
        "run_deadline_seconds",
        "wall_seconds",
        "seed",
    ):
        parser.add_argument(
            "--" + field.replace("_", "-"),
            type=int,
            default=LoadOptions.model_fields[field].default,
        )
    arguments = vars(parser.parse_args())
    matrix = arguments.pop("matrix")
    try:
        options = LoadOptions.model_validate(arguments)
        cases = scenarios(options, matrix)
    except ValueError:
        parser.error("参数超出允许范围；详细上限见tools/load_validation/README.md")

    async def execute() -> bool:
        for case in cases:
            experiment = LoadExperiment(case)
            directory = await experiment.execute()
            print(
                json.dumps(
                    {
                        "report": str(directory),
                        "status": experiment.fixture.manifest["status"],
                        "abort_reason": experiment.aborted,
                    },
                    ensure_ascii=False,
                )
            )
            if experiment.aborted or not experiment.cleanup_complete:
                return False
        return True

    try:
        success = asyncio.run(execute())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except ValueError:
        parser.error("目标校验失败；仅允许显式确认端口/库名的loopback asyncmy，且不能附加驱动选项")
    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
