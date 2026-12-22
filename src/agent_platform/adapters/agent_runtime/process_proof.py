"""本机进程身份与死亡证明；只接受可核验的内核进程信息。"""
import hashlib
import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final
from uuid import UUID

import psutil

from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


@dataclass(frozen=True, kw_only=True)
class WorkerProcessIdentity:
    """host 包含主机/启动/PID 命名空间，避免容器或重启后误认 PID。"""

    host: str
    pid: int
    process_started_at: datetime


class LocalProcessProof:
    """禁止通过租约、用户声明或 kill(pid,0) 单独证明死亡。"""

    PROBE_TIMEOUT_SECONDS: Final = 3
    PID_NAMESPACE: Final = Path("/proc/self/ns/pid")
    NAMESPACE_LINK: Final = re.compile(r"pid:\[([1-9][0-9]*)\]")

    @classmethod
    def _linux_ids(cls) -> tuple[str, str, str]:
        """优先保留原 machine-id 摘要；无该文件时用本次内核启动和真实 PID namespace 隔离容器。"""
        try:
            machine = Path("/etc/machine-id").read_text().strip()
        except FileNotFoundError:
            machine = ""
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        namespace = os.readlink(cls.PID_NAMESPACE)
        if machine:
            return machine, boot, namespace
        # 内核提供的随机 boot_id 隔离引导会话。nsfs 符号链接文本与解引用后的 inode 必须相符。
        parsed = UUID(boot)
        match = cls.NAMESPACE_LINK.fullmatch(namespace)
        if (
            parsed.version != 4
            or str(parsed) != boot.lower()
            or match is None
            or int(match[1]) != cls.PID_NAMESPACE.stat().st_ino
        ):
            raise ValueError("invalid kernel identity")
        return f"linux-boot-v1:{boot}", boot, namespace

    @staticmethod
    def host_id() -> str:
        """读取公开机器/启动标识；跨主机或 PID namespace 一律拒绝本机恢复。"""
        try:
            if sys.platform == "darwin":
                # getnode 在无 MAC 地址环境会随机生成，不能用作跨进程机器身份。
                # 内核 boot session UUID 同次启动稳定，且不同机器/重启均隔离。
                machine = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                    check=True, capture_output=True, text=True, timeout=LocalProcessProof.PROBE_TIMEOUT_SECONDS).stdout.strip()
                boot = machine
                namespace_path = LocalProcessProof.PID_NAMESPACE
                namespace = os.readlink(namespace_path) if namespace_path.exists() else "native"
            elif sys.platform == "linux":
                machine, boot, namespace = LocalProcessProof._linux_ids()
            else:
                raise ValueError("unsupported platform")
            if not machine or not boot:
                raise ValueError("missing host identity")
            value = {"hostname": socket.gethostname(), "machine": machine,
                     "boot": boot, "pid_namespace": namespace}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise DomainError("WORKER_PROOF_UNAVAILABLE", "无法读取稳定的本机启动身份", 409) from error
        return hashlib.sha256(canonical_json(value).encode()).hexdigest()

    def current(self) -> WorkerProcessIdentity:
        """由 Worker 自己注册真实 PID 和创建时刻，不能从任务参数指定。"""
        process = psutil.Process(os.getpid())
        return WorkerProcessIdentity(host=self.host_id(), pid=process.pid,
            process_started_at=datetime.fromtimestamp(process.create_time(), UTC).replace(tzinfo=None))

    def prove_dead(self, identity: WorkerProcessIdentity) -> str:
        """返回死亡证据类型；无权限/仍存活/异主机等不确定情况均拒绝。"""
        if identity.host != self.host_id():
            raise DomainError("WORKER_HOST_MISMATCH", "必须在记录的同一主机和 PID 命名空间执行恢复", 409)
        if identity.pid <= 0:
            raise DomainError("WORKER_EVIDENCE_MISSING", "Worker 进程证据无效", 409)
        try:
            process = psutil.Process(identity.pid)
            current_start = datetime.fromtimestamp(process.create_time(), UTC).replace(tzinfo=None)
            if current_start != identity.process_started_at:
                return "PID_REUSED"
        except (psutil.AccessDenied, psutil.ZombieProcess) as error:
            raise DomainError("WORKER_PROOF_UNAVAILABLE", "无法核验原 Worker 进程，禁止恢复", 409) from error
        except psutil.NoSuchProcess:
            return "PROCESS_ABSENT"
        raise DomainError("WORKER_STILL_ALIVE", "原 Worker 仍然存在，禁止并发恢复", 409)
