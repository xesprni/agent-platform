"""验证 Beat 自省、错误隔离以及同一 Broker 范围的 TLS/连接参数继承。"""

from unittest.mock import Mock

from celery import Celery
from redis.exceptions import ConnectionError as RedisConnectionError

from agent_platform.adapters.valkey_cluster import ValkeyBrokerTransport
from agent_platform.entrypoints.runtime_health import Role, RolePhase
from agent_platform.entrypoints.worker.beat import (
    BeatDefaults,
    ClusterTickChannel,
    DistributedBeatScheduler,
    TickChannel,
    TickOutcome,
)


def test_scheduler_inspection_is_passive_and_tls_is_preserved() -> None:
    for transport, channel in (
        ("rediss", TickChannel),
        (ValkeyBrokerTransport.PATH, ClusterTickChannel),
    ):
        with Celery("beat-inspect", broker="rediss://localhost:1/0", set_as_current=False) as app:
            tls = {"ssl_cert_reqs": "required", "ssl_check_hostname": True}
            app.conf.update(
                broker_transport=transport,
                broker_use_ssl=tls,
                broker_transport_options={"global_keyprefix": "{isolated}:", "socket_timeout": 5},
                beat_schedule={BeatDefaults.ENTRY: {"task": BeatDefaults.TASK, "schedule": 5}},
                agent_platform_beat_lease_seconds=15,
            )
            lazy = DistributedBeatScheduler(app, lazy=True)
            assert not hasattr(lazy, "publisher")
            lazy.close()
            scheduler = DistributedBeatScheduler(app)
            try:
                connection = scheduler.publisher.connection
                assert connection.ssl == tls
                assert connection.transport_options["global_keyprefix"] == "{isolated}:"
                assert connection.get_transport_cls().Channel is channel
            finally:
                scheduler.close()


def test_redis_failure_never_falls_back_to_local_publication() -> None:
    with Celery("beat-outage", broker="redis://localhost:1/0", set_as_current=False) as app:
        app.conf.update(
            beat_schedule={BeatDefaults.ENTRY: {"task": BeatDefaults.TASK, "schedule": 60}},
            agent_platform_beat_lease_seconds=15,
        )
        scheduler = DistributedBeatScheduler(app)
        activity = scheduler.publisher.activity
        scheduler.publisher = Mock(activity=activity)
        scheduler.health = Mock()
        scheduler.publisher.poll.side_effect = [
            RedisConnectionError("断线"),
            RolePhase.STANDBY,
            RolePhase.ACTIVE,
        ]
        for phase in (RolePhase.UNAVAILABLE, RolePhase.STANDBY, RolePhase.ACTIVE):
            assert scheduler.tick() == BeatDefaults.POLL_SECONDS
            scheduler.health.report.assert_called_with(Role.BEAT, phase, beat=activity)
        scheduler.publisher.close.assert_called_once()
        scheduler.close()
        scheduler.health.report.assert_called_with(Role.BEAT, RolePhase.STOPPED)


def test_only_acknowledged_enqueue_advances_local_publish_time(monkeypatch) -> None:
    with Celery("beat-sample", broker="redis://localhost:1/0", set_as_current=False) as app:
        app.conf.update(
            beat_schedule={BeatDefaults.ENTRY: {"task": BeatDefaults.TASK, "schedule": 5}},
            agent_platform_beat_lease_seconds=15,
        )
        scheduler = DistributedBeatScheduler(app)
        publisher = scheduler.publisher
        channel = Mock(spec=TickChannel)
        publisher.channel = channel
        monkeypatch.setattr("agent_platform.entrypoints.worker.beat.Producer", Mock())
        outcomes = iter(
            (TickOutcome.STANDBY, TickOutcome.RENEWED, TickOutcome.PUBLISHED, TickOutcome.RENEWED)
        )

        def deliver(*args, **kwargs):
            channel.outcome = next(outcomes)

        monkeypatch.setattr(app, "send_task", deliver)
        try:
            assert publisher.activity.tick_interval_seconds == 5
            assert publisher.activity.lease_seconds == 15
            assert publisher.poll() == RolePhase.STANDBY
            assert publisher.poll() == RolePhase.ACTIVE
            assert publisher.activity.last_published_at is None
            assert publisher.poll() == RolePhase.ACTIVE
            acknowledged = publisher.activity.last_published_at
            assert acknowledged is not None and acknowledged.utcoffset().total_seconds() == 0
            assert publisher.poll() == RolePhase.ACTIVE
            assert publisher.activity.last_published_at == acknowledged
        finally:
            scheduler.close()
