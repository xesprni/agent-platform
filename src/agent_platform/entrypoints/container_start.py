"""以同一容器的 PID 1 管理 API、组合 Worker、Beat、Kafka 接入和结果投递。

公共 Apollo 入口已加载本环境配置。各角色继承相同的环境、私有心跳目录及启动代数。
直接运行 Uvicorn/Celery 时不经过本模块。Supervisor 的原生信号处理负责回收子进程。
"""

import asyncio
import os
import signal
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final
from uuid import uuid4

from pydantic import Field, ValidationError
from supervisor import childutils, supervisord

from agent_platform.entrypoints.runtime_health import CombinedRoleSettings, CombinedRuntimeEnv


class ContainerOptions(CombinedRoleSettings):
    """单副本预算。并发 1–64、防止错误配置无界 fork；停机排空时限 1–3600 秒。"""

    api_port: int = Field(default=8080, validation_alias="AGENT_PLATFORM_API_PORT", ge=1, le=65535)
    worker_concurrency: int = Field(
        default=2, validation_alias="AGENT_PLATFORM_WORKER_CONCURRENCY", ge=1, le=64
    )
    rule_concurrency: int | None = Field(
        default=None, validation_alias="AGENT_PLATFORM_WORKER_RULE_CONCURRENCY", ge=1, le=64
    )
    agent_concurrency: int | None = Field(
        default=None, validation_alias="AGENT_PLATFORM_WORKER_AGENT_CONCURRENCY", ge=1, le=64
    )
    control_concurrency: int | None = Field(
        default=None, validation_alias=CombinedRuntimeEnv.CONTROL_CONCURRENCY, ge=1, le=64
    )

    @property
    def split_workers(self) -> bool:
        """保留显式旧池部署的资源上限，默认或指定任何分队列配置时隔离。"""
        return "worker_concurrency" not in self.model_fields_set or any(
            value is not None
            for value in (self.rule_concurrency, self.agent_concurrency, self.control_concurrency)
        )

    stop_seconds: int = Field(
        default=25, validation_alias="AGENT_PLATFORM_CONTAINER_STOP_SECONDS", ge=1, le=3600
    )


class SupervisorFiles:
    """启动文件均位于镜像包或当前副本本次启动的私有目录。"""

    CONFIG: Final = Path(__file__).with_name("supervisord.conf")
    FAILURE: Final = "fatal"


def _shutdown_on_fatal() -> None:
    """持续监听启动重试耗尽事件，通知 PID 1 排空其他角色，并保留非零退出原因。"""
    parent = os.getppid()
    childutils.listener.wait()
    directory = Path(os.environ[CombinedRuntimeEnv.DIRECTORY])
    (directory / SupervisorFiles.FAILURE).touch()
    childutils.listener.ok()
    os.kill(parent, signal.SIGTERM)
    # 等待管理器终止监听器，避免在优雅关闭尚未开始时重新拉起此监听器。
    signal.pause()


async def prepare_database() -> None:
    """PID 1 在 Supervisor 及重试监控启动前完成迁移。子进程仍独立核对版本。"""
    from agent_platform.bootstrap.config import Settings
    from agent_platform.bootstrap.database import Database

    database = Database(Settings())
    try:
        await database.prepare()
    finally:
        await database.close()


async def _prepare_until_stopped() -> None:
    """在 PID 1 的主事件循环接收终止请求，取消迁移并等待其销毁独占连接。"""
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("启动检查必须在事件循环任务内执行")

    def stop() -> None:
        # 重复信号不能打断连接失效和池关闭。
        if not task.cancelling():
            task.cancel()

    registered = []
    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop)
            registered.append(signum)
        print("组合容器开始检查应用库", flush=True)
        await prepare_database()
    finally:
        for signum in registered:
            loop.remove_signal_handler(signum)


def main() -> int:
    """在当前 PID 前台运行 Supervisor；正常停止返回 0，永久启动失败返回非零。"""
    try:
        options = ContainerOptions()
    except ValidationError:
        print(
            "组合容器启动参数无效，请核对角色开关、API 端口、Worker 并发和停机时限", file=sys.stderr
        )
        return 2
    if not options.split_workers:
        # 直接运行旧入口需兼容已有 PID 数量和混合队列契约。镜像公共入口总会设置 control。
        print(
            "旧版直接启动方式使用混合 Worker。设置 AGENT_PLATFORM_WORKER_CONTROL_CONCURRENCY=1 可隔离三队列。",
            file=sys.stderr,
        )
    from agent_platform.bootstrap.schema import SchemaError
    from agent_platform.shared.contracts import DomainError

    try:
        asyncio.run(_prepare_until_stopped())
    except (asyncio.CancelledError, KeyboardInterrupt):
        print("组合容器收到停止请求，已取消数据库准备", file=sys.stderr, flush=True)
        return 1
    except Exception as error:
        # 驱动异常、Pydantic 输入及领域错误都可能绑定部署参数或凭据，仅公开固定分类。
        if isinstance(error, ValidationError):
            detail = "部署配置无效"
        elif isinstance(error, SchemaError):
            detail = "应用库迁移或结构检查失败"
        elif isinstance(error, DomainError):
            detail = "持久化组件初始化失败"
        else:
            detail = "数据库准备异常"
        print(f"组合容器启动终止，{detail}", file=sys.stderr, flush=True)
        return 1
    print("组合容器应用库已就绪，开始启动服务", flush=True)
    with TemporaryDirectory(prefix="agent-platform-runtime-") as directory:
        os.environ.update(
            {
                CombinedRuntimeEnv.DIRECTORY: directory,
                CombinedRuntimeEnv.GENERATION: uuid4().hex,
                # 在 Apollo 合并后补默认值，让显式关闭优先于组合部署默认值。
                CombinedRuntimeEnv.KAFKA_INGRESS: str(options.kafka_ingress_enabled).lower(),
                CombinedRuntimeEnv.RESULT_DELIVERY: str(options.delivery_enabled).lower(),
                "AGENT_PLATFORM_API_PORT": str(options.api_port),
                "AGENT_PLATFORM_WORKER_CONCURRENCY": str(options.worker_concurrency),
                "AGENT_PLATFORM_COMBINED_SPLIT_WORKERS": str(options.split_workers).lower(),
                "AGENT_PLATFORM_COMBINED_LEGACY_WORKER": str(not options.split_workers).lower(),
                "AGENT_PLATFORM_WORKER_RULE_CONCURRENCY": str(
                    options.rule_concurrency or options.worker_concurrency
                ),
                "AGENT_PLATFORM_WORKER_AGENT_CONCURRENCY": str(
                    options.agent_concurrency or options.worker_concurrency
                ),
                CombinedRuntimeEnv.CONTROL_CONCURRENCY: str(
                    options.control_concurrency or CombinedRuntimeEnv.DEFAULT_CONTROL_CONCURRENCY
                ),
                "AGENT_PLATFORM_CONTAINER_STOP_SECONDS": str(options.stop_seconds),
            }
        )
        supervisord.main(["-n", "-c", str(SupervisorFiles.CONFIG)])
        return int((Path(directory) / SupervisorFiles.FAILURE).exists())


if __name__ == "__main__":
    if sys.argv[1:] == ["watch-fatal"]:
        _shutdown_on_fatal()
    else:
        sys.exit(main())
