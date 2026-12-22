"""镜像公共入口：按部署开关装载 Apollo 配置，再以原 PID 运行指定服务或运维命令。"""

import os
import sys

import httpx

from agent_platform.bootstrap.apollo import ApolloConfigError, runtime_environment


def main() -> int:
    """成功时 exec 原命令；失败时仅打印可公开的原因，返回非零退出码。"""
    command = sys.argv[1:]
    if not command:
        print("缺少需要启动的服务命令", file=sys.stderr)
        return 2
    try:
        with httpx.Client() as client:
            environment = runtime_environment(os.environ, client)
        os.execvpe(command[0], command, environment)
    except ApolloConfigError as error:
        print(error, file=sys.stderr)
    except OSError:
        print("无法执行指定的服务命令，请核对命令、执行权限及环境大小", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
