"""真实MySQL、应用凭据和Worker验证HTTP/入站WS绑定Workflow，不替换业务服务。"""
import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_application_open_api import application_qa as application_qa
from test_application_open_api import registered
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.workflow_triggers.models import WorkflowTriggerRun

pytestmark = pytest.mark.integration


def event(request_id=None):
    return {"request_id": request_id or new_id(), "business_id": "WORKFLOW-TRIGGER-QA", "subject_id": "QA-USER", "event_time": datetime.now(UTC).isoformat(), "data": {}}


async def create_trigger(qa, app, kind="HTTP", **values):
    client, admin, policy_id = qa[2:]
    body = {"operation_id": new_id(), "kind": kind, "name": f"{kind}实例", "policy_id": policy_id, "application_id": app["id"], "enabled": True, **values}
    response = await client.post("/admin/riskcenter/workflow-triggers", headers=admin, json=body)
    assert response.status_code == 201, response.text
    return response.json(), body


async def test_http_trigger_real_worker_idempotency_history_and_pause(application_qa):
    qa = application_qa
    db, settings, client, admin, _ = qa
    app, credential = await registered(qa)
    trigger, body = await create_trigger(qa, app)
    repeated_create = await client.post("/admin/riskcenter/workflow-triggers", headers=admin, json=body)
    assert repeated_create.status_code == 201 and repeated_create.json()["id"] == trigger["id"]
    incompatible = await client.post("/admin/riskcenter/workflow-triggers", headers=admin, json={**body, "name": "不同参数"})
    assert incompatible.status_code == 409
    headers = {"Authorization": f"Bearer {credential['client_secret']}"}
    command = event()
    accepted = await client.post(trigger["endpoint"], headers=headers, json=command)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["run_id"]
    repeated = await client.post(trigger["endpoint"], headers=headers, json=command)
    assert repeated.status_code == 202 and repeated.json()["run_id"] == run_id
    runtime = Runtime(db, settings)
    try:
        await WorkerExecutor(db, settings, runtime).execute(run_id)
    finally:
        await runtime.close()
    async with db.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == run_id))
        assert run.status == "SUCCEEDED", run.error
        assert run.result["score"] == 7 and run.source_kind == "HTTP"
        assert await session.get(WorkflowTriggerRun, run.id) is not None
    history = await client.get(f"/admin/riskcenter/workflow-triggers/{trigger['id']}/runs", headers=admin)
    assert history.json()["total"] == 1 and history.json()["items"][0]["id"] == run_id
    changed = await client.patch(f"/admin/riskcenter/workflow-triggers/{trigger['id']}", headers=admin,
        json={"expected_revision": 1, "name": trigger["name"], "description": "暂停验收", "enabled": False})
    assert changed.status_code == 200
    assert (await client.post(trigger["endpoint"], headers=headers, json=event())).status_code == 409
    stale = await client.patch(f"/admin/riskcenter/workflow-triggers/{trigger['id']}", headers=admin,
        json={"expected_revision": 1, "name": trigger["name"], "enabled": True})
    assert stale.status_code == 409
    app2, credential2 = await registered(qa)
    wrong = await client.post(trigger["endpoint"], headers={"Authorization": f"Bearer {credential2['client_secret']}"}, json=event())
    assert wrong.status_code == 404


async def test_category_and_instance_idempotency_do_not_cross(application_qa):
    qa = application_qa
    client, admin = qa[2:4]
    app, credential = await registered(qa)
    first, _ = await create_trigger(qa, app)
    second, _ = await create_trigger(qa, app)
    socket, _ = await create_trigger(qa, app, "WEBSOCKET")
    command = event()
    headers = {"Authorization": f"Bearer {credential['client_secret']}"}
    assert (await client.post(first["endpoint"], headers=headers, json=command)).status_code == 202
    assert (await client.post(second["endpoint"], headers=headers, json=command)).status_code == 409
    assert (await client.post(socket["endpoint"].replace('/ws','/invoke'), headers=headers, json=event())).status_code == 404
    for kind, expected in [("HTTP", 2), ("WEBSOCKET", 1)]:
        directory = await client.get(f"/admin/riskcenter/workflow-triggers?kind={kind}&limit=1", headers=admin)
        assert directory.json()["total"] == expected
        assert len(directory.json()["items"]) == 1 and directory.json()["items"][0]["kind"] == kind


async def test_websocket_frames_real_worker_and_revocation(application_qa):
    qa = application_qa
    db, settings, _, admin, _ = qa
    app, credential = await registered(qa)
    trigger, _ = await create_trigger(qa, app, "WEBSOCKET")
    command = event()
    def conversation():
        # TestClient自己的lifespan/事件循环创建真实数据库池，不能跨线程共享原池。
        with TestClient(create_app(settings)) as client:
            with client.websocket_connect(trigger["endpoint"]) as socket:
                socket.send_json({"type": "authenticate", "access_token": credential["client_secret"]})
                assert socket.receive_json()["type"] == "ready"
                socket.send_json(command)
                accepted = socket.receive_json()
                assert accepted["type"] == "accepted", accepted
                socket.send_json(command)
                assert socket.receive_json()["run_id"] == accepted["run_id"]
                # 在同一WS会话期间停用凭据，下一帧必须重新认证失败。
                disabled = client.delete(f"/admin/riskcenter/applications/{app['id']}/credentials/{credential['credential']['id']}", headers=admin)
                assert disabled.status_code == 204, disabled.text
                socket.send_json(event())
                assert socket.receive_json()["error"]["code"] == "UNAUTHENTICATED"
                return accepted["run_id"]
    run_id = await asyncio.to_thread(conversation)
    runtime = Runtime(db, settings)
    try:
        await WorkerExecutor(db, settings, runtime).execute(run_id)
    finally:
        await runtime.close()
    async with db.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == run_id))
        assert run.status == "SUCCEEDED", run.error
        assert run.source_kind == "WEBSOCKET" and run.result["score"] == 7


async def test_websocket_rejects_wrong_auth_and_disabled_instance(application_qa):
    qa = application_qa
    settings, client, admin = qa[1:4]
    app, credential = await registered(qa)
    trigger, _ = await create_trigger(qa, app, "WEBSOCKET", enabled=False)
    def rejects():
        with TestClient(create_app(settings)) as client:
            with client.websocket_connect(trigger["endpoint"]) as socket:
                socket.send_json({"type": "authenticate", "access_token": "bza_" + "x"*40})
                assert socket.receive_json()["error"]["code"] == "UNAUTHENTICATED"
            with client.websocket_connect(trigger["endpoint"], headers={"Authorization": f"Bearer {credential['client_secret']}"}) as socket:
                assert socket.receive_json()["error"]["code"] == "TRIGGER_DISABLED"
    await asyncio.to_thread(rejects)


async def test_unpublished_and_paused_workflow_cannot_accept_new_events(application_qa):
    qa = application_qa
    database, settings, client, admin, policy_id = qa
    application, credential = await registered(qa)
    draft = await client.post('/admin/riskcenter/policies', headers=admin, json={'name':'待发布Workflow','scenario':new_id()})
    assert draft.status_code == 201
    forbidden = await client.post('/admin/riskcenter/workflow-triggers', headers=admin, json={
        'operation_id':new_id(), 'kind':'HTTP', 'name':'未发布来源', 'application_id':application['id'], 'policy_id':draft.json()['id'], 'enabled':True})
    assert forbidden.status_code == 409 and forbidden.json()['error']['code'] == 'POLICY_NOT_PUBLISHED'
    trigger, _ = await create_trigger(qa, application)
    headers = {'Authorization':f"Bearer {credential['client_secret']}"}
    command = event()
    accepted = await client.post(trigger['endpoint'], headers=headers, json=command)
    assert accepted.status_code == 202
    policy = (await client.get(f'/admin/riskcenter/policies/{policy_id}', headers=admin)).json()
    paused = await client.patch(f'/admin/riskcenter/policies/{policy_id}/state', headers=admin, json={
        'expected_revision':policy['lifecycle_revision'], 'expected_active_version':policy['active_version'], 'paused':True, 'reason':'验证入口暂停与既有运行边界'})
    assert paused.status_code == 200, paused.text
    denied = await client.post(trigger['endpoint'], headers=headers, json=event())
    assert denied.status_code == 409 and denied.json()['error']['code'] == 'POLICY_PAUSED'
    repeated = await client.post(trigger['endpoint'], headers=headers, json=command)
    assert repeated.status_code == 202 and repeated.json()['run_id'] == accepted.json()['run_id']
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(accepted.json()['run_id'])
    finally:
        await runtime.close()
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted.json()['run_id']))
        assert run.status == 'SUCCEEDED', run.error


async def test_websocket_invalid_frame_and_message_budget(application_qa):
    qa = application_qa
    settings = qa[1]
    application, credential = await registered(qa)
    trigger, _ = await create_trigger(qa, application, 'WEBSOCKET')
    def conversation():
        with TestClient(create_app(settings)) as client:
            with client.websocket_connect(trigger['endpoint'], headers={'Authorization':f"Bearer {credential['client_secret']}"}) as socket:
                assert socket.receive_json()['type'] == 'ready'
                socket.send_text('{invalid-json')
                assert socket.receive_json()['error']['code'] == 'INVALID_INPUT'
                socket.send_text('x' * (1048576 + 1))
                response = socket.receive_json()
                assert response['error']['code'] == 'REQUEST_TOO_LARGE'
                assert 'access_token' not in str(response)
    await asyncio.to_thread(conversation)


async def test_kafka_event_executes_bound_workflow_worker(trigger_context):
    """Kafka标准化接入记录经真实路由服务和Worker执行所绑定的Workflow。"""
    from test_kafka_triggers import capture, record, trigger_command

    from agent_platform.modules.kafka_triggers.reader import KafkaRouteReader
    from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
    from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
    from agent_platform.modules.messages.schemas import MessageQuery
    from agent_platform.modules.runs.service import RunService

    database, settings, actor, connection_id, policy, _, _ = trigger_context
    trigger = await KafkaTriggerService(database, settings).create(trigger_command(connection_id, policy.uid), actor)
    receipt = await capture(database, settings, trigger.subscription_id, record())
    await KafkaRouteService(database, settings).tick()
    routes = (await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)).items
    assert len(routes) == 1 and routes[0].policy_id == policy.uid
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(routes[0].run_id)
    finally:
        await runtime.close()
    result = await RunService(database, settings).get(routes[0].run_id, actor)
    assert result.status == 'SUCCEEDED', result.error
    assert result.policy_id == policy.id and result.source_kind == 'KAFKA'
    assert result.result == {'score':9} and result.trace[0]['node_id'] == 'result'
