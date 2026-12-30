import asyncio
import json
import os
import tempfile
import time
import uuid

import pytest
from test_voice_consumer import FakeDriver, FakeFrameSource

from os_agent.voice_consumer import VoiceConsumer
from os_agent.voice_server import VoiceServer

_CLIENTS: list = []


@pytest.fixture
async def server():
    drv = FakeDriver()
    published: list = []
    consumer = VoiceConsumer(
        session_id="s1",
        driver=drv,
        publish_bus=lambda ev: published.append(ev) or asyncio.sleep(0),
        frame_source=FakeFrameSource(),
    )
    sock = os.path.join(tempfile.mkdtemp(prefix="fvstest"), "v.sock")
    srv = VoiceServer(sock, consumer)
    await srv.start()
    yield srv, consumer, drv, published
    for _r, w in _CLIENTS:
        w.close()
    await asyncio.gather(*(w.wait_closed() for _, w in _CLIENTS), return_exceptions=True)
    _CLIENTS.clear()
    await srv.close()


async def _client(sock_path):
    r, w = await asyncio.open_unix_connection(sock_path)
    _CLIENTS.append((r, w))
    # give the server's connection callback a turn before publishing
    await asyncio.sleep(0.05)
    return r, w


async def test_action_event_reaches_consumer_via_uds(server):
    srv, consumer, drv, published = server
    r, w = await _client(srv.path)
    event = {
        "type": "os.action",
        "schema_version": "1.0",
        "event_id": uuid.uuid4().hex,
        "session_id": "s1",
        "seq": 1,
        "ts_ms": int(time.time() * 1000),
        "step_id": "st1",
        "plan_epoch": 1,
        "op": "click",
        "target": {"display_id": 0, "xy": [0.5, 0.5]},
    }
    w.write((json.dumps(event) + "\n").encode())
    await w.drain()
    await asyncio.sleep(0.05)
    assert len(drv.dispatched) == 1
    w.close()


async def test_consumer_outbound_events_stream_back(server):
    srv, consumer, drv, published = server
    r, w = await _client(srv.path)
    await consumer.on_physical_preempt(source="physical_input", reason="mouse")
    line = await asyncio.wait_for(r.readline(), timeout=2)
    ev = json.loads(line)
    assert ev["type"] == "control.preempt"
    assert ev["source"] == "physical_input"
    w.close()


async def test_malformed_line_does_not_kill_server(server):
    srv, consumer, drv, published = server
    r, w = await _client(srv.path)
    w.write(b"{broken json\n")
    await w.drain()
    await asyncio.sleep(0.05)
    event = {
        "type": "os.action",
        "schema_version": "1.0",
        "event_id": uuid.uuid4().hex,
        "session_id": "s1",
        "seq": 1,
        "ts_ms": int(time.time() * 1000),
        "step_id": "st1",
        "plan_epoch": 1,
        "op": "click",
        "target": {"display_id": 0, "xy": [0.5, 0.5]},
    }
    w.write((json.dumps(event) + "\n").encode())
    await w.drain()
    await asyncio.sleep(0.05)
    assert len(drv.dispatched) == 1
    w.close()


async def test_multiple_clients_all_receive_outbound(server):
    srv, consumer, drv, published = server
    clients = [await _client(srv.path) for _ in range(3)]
    await consumer.on_physical_preempt(source="physical_input")
    for r, _ in clients:
        line = await asyncio.wait_for(r.readline(), timeout=2)
        assert json.loads(line)["type"] == "control.preempt"
    for _, w in clients:
        w.close()


async def test_stale_socket_file_replaced_on_start():
    drv = FakeDriver()
    consumer = VoiceConsumer("s1", drv, lambda ev: asyncio.sleep(0), FakeFrameSource())
    sock = os.path.join(tempfile.mkdtemp(prefix="fvstest"), "v.sock")
    open(sock, "w").close()  # stale file at the path
    srv = VoiceServer(sock, consumer)
    await srv.start()
    r, w = await _client(srv.path)
    w.close()
    await srv.close()
