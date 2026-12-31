"""The ``idempotency_key`` setting of the destinations that send messages.

It was in the code but no step used it, so a second run sent every row again
(fixed 2026-12-31).
"""

import json

import duckdb
import pytest

from revoluzen_flow.nodes import sinks, streams
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.sinks.dedupe_store import get_dedupe_store
from revoluzen_flow.storage.database import Database

ORDERS = "SELECT * FROM (VALUES (1, 'a'), (2, 'b'), (3, 'c')) t(order_id, name)"


@pytest.fixture(autouse=True)
def memory(tmp_path):
    store = get_dedupe_store()
    before, db = store._db, Database(str(tmp_path / "flow.db"))
    store.set_db(db)
    yield db
    store.set_db(before)
    db.close()


def run(node, sql=ORDERS, workflow="p1", **params):
    ctx = ExecutionContext(duckdb.connect())
    ctx.workflow_id = workflow
    ctx.set_result("in", ctx.conn.sql(sql))
    out = node({"_input_step_ids": ["in"], "_step_id": "s1", **params}).execute(ctx)
    return out.fetchall()


@pytest.fixture
def api(monkeypatch):
    sent = []
    monkeypatch.setattr(sinks.ApiSinkNode, "_send_request",
                        lambda self, url, method, headers, body: sent.append(json.loads(body)))
    return sent


API = {"url": "https://api.example.com/in"}


def test_without_a_key_every_run_sends_every_row(api):
    run(sinks.ApiSinkNode, **API)
    run(sinks.ApiSinkNode, **API)
    assert [len(body) for body in api] == [3, 3]


def test_a_second_run_sends_only_the_new_rows(api):
    run(sinks.ApiSinkNode, idempotency_key="{order_id}", **API)
    passed_on = run(sinks.ApiSinkNode, ORDERS + " UNION ALL SELECT 4, 'd'", idempotency_key="{order_id}", **API)
    assert [[r["order_id"] for r in body] for body in api] == [[1, 2, 3], [4]]
    assert len(passed_on) == 4  # the next step still gets every row


def test_no_request_when_every_row_was_sent(api):
    for _ in range(2):
        run(sinks.ApiSinkNode, idempotency_key="{order_id}", **API)
    assert len(api) == 1


def test_a_failure_part_way_repeats_only_what_was_not_sent(monkeypatch):
    sent, broken = [], [True]

    def send(self, url, method, headers, body):
        row = json.loads(body)
        if broken[0] and row["order_id"] == 3:
            raise ValueError("the server is down")
        sent.append(row["order_id"])

    monkeypatch.setattr(sinks.ApiSinkNode, "_send_request", send)
    settings = dict(API, batch_mode="per_record", idempotency_key="{order_id}")
    with pytest.raises(ValueError, match="down"):
        run(sinks.ApiSinkNode, **settings)
    broken[0] = False
    run(sinks.ApiSinkNode, **settings)
    assert sent == [1, 2, 3]


def test_each_pipeline_has_its_own_memory(api):
    for workflow in ("p1", "p2"):
        run(sinks.ApiSinkNode, workflow=workflow, idempotency_key="{order_id}", **API)
    assert len(api) == 2


def test_one_key_twice_in_a_run_is_sent_once_and_rows_without_a_key_always(api):
    rows = "SELECT * FROM (VALUES (1, 'a'), (1, 'b'), (NULL, 'c'), (NULL, 'd')) t(order_id, name)"
    for _ in range(2):
        run(sinks.ApiSinkNode, rows, idempotency_key="{order_id}", **API)
    assert [[r["name"] for r in body] for body in api] == [["a", "c", "d"], ["c", "d"]]


@pytest.mark.parametrize("key, says", [("{order}", "order, which is not in"), ("order_id", "names no column")])
def test_a_key_that_cannot_work_stops_before_anything_is_sent(api, key, says):
    with pytest.raises(ValueError, match=says):
        run(sinks.ApiSinkNode, idempotency_key=key, **API)
    assert api == []


def test_a_row_is_sent_again_after_the_days_have_passed(api, memory):
    run(sinks.ApiSinkNode, idempotency_key="{order_id}", **API)
    memory.execute_write("UPDATE sink_idempotency SET expires_at = '2020-01-01T00:00:00+00:00'")
    run(sinks.ApiSinkNode, idempotency_key="{order_id}", **API)
    assert [len(body) for body in api] == [3, 3]


@pytest.mark.parametrize("days", ["0", "-1", "soon"])
def test_days_must_be_a_number_above_zero(api, days):
    with pytest.raises(ValueError, match="above 0"):
        run(sinks.ApiSinkNode, idempotency_key="{order_id}", idempotency_ttl_days=days, **API)


def test_kafka_leaves_out_sent_rows(monkeypatch):
    from revoluzen_flow.streams import connection, kafka

    sent = []
    monkeypatch.setattr(connection, "saved_connection",
                        lambda ctx, cid, who: ({"brokers": "k:9092"}, "kafka"))
    monkeypatch.setattr(kafka, "write", lambda settings, topic, messages, *a, **k: sent.append(len(messages)))
    for _ in range(2):
        run(sinks.KafkaSinkNode, connection_id="c", topic="t", idempotency_key="{order_id}")
    assert sent == [3]


@pytest.mark.parametrize("node", [streams.KinesisSinkNode, streams.SqsSinkNode, streams.PubSubSinkNode,
                                  streams.EventHubSinkNode, streams.MqttSinkNode, streams.RabbitMqSinkNode,
                                  streams.NatsSinkNode, streams.PulsarSinkNode])
def test_streams_and_queues_leave_out_sent_rows(monkeypatch, node):
    from revoluzen_flow.streams import connection

    sent = []
    monkeypatch.setattr(connection, "saved_connection", lambda ctx, cid, who: ({}, node.system))
    monkeypatch.setattr(node, "write", lambda self, ctx, config, target, items, who: sent.append(len(items)))
    for _ in range(2):
        run(node, connection_id="c", idempotency_key="{order_id}", **{node.target: "t"})
    assert sent == [3]
    assert "idempotency_key" in {p["name"] for p in node.param_schema()}


def test_email_holds_only_the_new_rows(monkeypatch):
    sent = []

    class Server:
        def __init__(self, *a, **k): pass
        def starttls(self): pass
        def login(self, *a): pass
        def quit(self): pass
        def send_message(self, msg):
            sent.append(next(msg.iter_attachments()).get_content())

    monkeypatch.setattr(sinks.smtplib, "SMTP", Server)
    settings = {"smtp_host": "mail", "to_addresses": "a@example.com", "idempotency_key": "{order_id}"}
    run(sinks.EmailSinkNode, **settings)
    run(sinks.EmailSinkNode, **settings)
    passed_on = run(sinks.EmailSinkNode, ORDERS + " UNION ALL SELECT 4, 'd'", **settings)
    assert [text.split() for text in sent] == [["order_id,name", "1,a", "2,b", "3,c"], ["order_id,name", "4,d"]]
    assert len(passed_on) == 4 and len(passed_on[0]) == 2


@pytest.mark.parametrize("step", [
    {"type": "api_sink", "params": {}},
    {"type": "destination", "params": {"connector_type": "rest_api", "connection_id": "c"}},
    {"type": "destination", "params": {"connector_type": "webhook", "connection_id": "c"}},
])
def test_in_a_real_run_of_a_pipeline(api, step, tmp_path):
    """The step must know its pipeline and its own id, or nothing is remembered."""
    from revoluzen_flow.engine.executor import WorkflowExecutor
    from revoluzen_flow.ir.schema import Workflow

    orders = tmp_path / "orders.csv"
    orders.write_text("order_id,name\n1,a\n2,b\n", encoding="utf-8")
    workflow = Workflow(
        name="p", connections=[{"from_step": "rows", "to_step": "send"}],
        steps=[{"id": "rows", "type": "csv_source", "params": {"file_path": str(orders)}},
               {"id": "send", "type": step["type"],
                "params": {**step["params"], **API, "idempotency_key": "{order_id}"}}])
    for _ in range(2):
        result = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow, full_run=True)
        assert result.status == "success", result
    assert len(api) == 1
