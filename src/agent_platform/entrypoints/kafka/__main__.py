"""旧 Kafka 结果输出进程；触发器输入使用独立 kafka_triggers 入口。"""

import asyncio

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.entrypoints.kafka.bridge import KafkaBridge


async def main() -> None:
    """配置缺失直接退出，不启动空转进程或匿名消费者。"""
    settings = Settings()
    kafka = KafkaSettings()
    database = Database(settings)
    try:
        await database.prepare()
        await KafkaBridge(database, settings, kafka).serve()
    finally:
        await database.close()


if __name__ == "__main__":
    asyncio.run(main())
