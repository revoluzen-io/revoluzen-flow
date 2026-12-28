"""The chat keeps every step a request names, and changes the open pipeline."""

from __future__ import annotations

import duckdb
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from revoluzen_flow.api import planner as api
from revoluzen_flow.planner.edit_draft import describe_for_model, edit_with_rules
from revoluzen_flow.planner.request_parts import read_request, to_condition
from revoluzen_flow.planner.rule_planner import RulePlanner


def _steps(text):
    result = RulePlanner().plan(text)
    assert result.workflow is not None, result.explanation
    return [(s.type.value, s.params) for s in result.workflow.steps], result


# ── New pipelines ─────────────────────────────────────────────────────────

def test_every_step_is_kept_in_the_order_it_was_written():
    steps, _ = _steps(
        "Load sales.csv, remove duplicates by id, rename cust to customer, "
        "group by region with sum of amount, sort by region, write to a CSV file")
    assert steps == [
        ("csv_source", {"file_path": "sales.csv"}),
        ("deduplicate", {"key": ["id"], "strategy": "keep_first"}),
        ("rename", {"mappings": {"cust": "customer"}, "keep_unmapped": True}),
        ("aggregate", {"group_by": ["region"],
                       "functions": [{"column": "amount", "function": "SUM", "alias": "sum_amount"}]}),
        ("sort", {"sort_by": ["region"]}),
        ("file_sink", {"file_path": "output/result.csv"}),
    ]


@pytest.mark.parametrize("ending,path", [
    ("save to Excel", "output/result.xlsx"), ("writes a CSV file", "output/result.csv"),
    ("export it as json", "output/result.json"), ("save to out/big.parquet", "out/big.parquet"),
    ("save it", "output/result.parquet"),
])
def test_the_output_is_the_format_that_was_asked_for(ending, path):
    steps, _ = _steps(f"Load orders.csv, sort by id, {ending}")
    assert steps[-1] == ("file_sink", {"file_path": path})
    assert steps[0][1] == {"file_path": "orders.csv"}


def test_a_column_called_total_adds_no_aggregate():
    steps, _ = _steps("Read orders.csv where created_at after 2024-01-01 and total > 5, write to out.json")
    assert [kind for kind, _ in steps] == ["csv_source", "filter", "file_sink"]
    assert steps[1][1] == {"condition": "created_at > '2024-01-01' AND total > 5"}


def test_what_cannot_be_read_is_said_and_not_guessed():
    steps, result = _steps("make a pipeline from orders.csv to parquet with only paid orders")
    assert [kind for kind, _ in steps] == ["csv_source", "file_sink"]
    assert "only paid orders" in result.notes


def test_cleaning_next_to_a_real_step_is_mentioned():
    steps, result = _steps("Load orders.csv, clean it, sort by id, write to csv")
    assert [kind for kind, _ in steps] == ["csv_source", "sort", "file_sink"]
    assert "clean it" in result.notes


@pytest.mark.parametrize("words,sql", [
    ("amount is more than 1,000", "amount > 1000"),
    ("status is not cancelled", "status != 'cancelled'"),
    ("email is not empty", "email IS NOT NULL"),
    ("qty between 5 and 10", "qty BETWEEN 5 AND 10"),
    ("name contains o'neil", None),
    ("city starts with Lon", "city ILIKE 'Lon%'"),
    ("status = 'paid' or status = 'sent'", "status = 'paid' OR status = 'sent'"),
    ("price * qty > 100", "price * qty > 100"),
    ("paid orders", None),
])
def test_conditions(words, sql):
    assert to_condition(words) == sql
    if sql:
        duckdb.sql(
            "SELECT * FROM (SELECT 1 amount, 'x' status, 'e' email, 1 qty, 'c' city, 2.0 price) WHERE " + sql).fetchall()


def test_long_text_is_read_quickly():
    import time
    start = time.monotonic()
    for text in ("a " * 2000, "add " * 1000, "sort by " + "a, " * 1200, "-" * 4000, "keep rows where " + "x and " * 600, "'" * 4000):
        read_request(text[:4000])
        edit_with_rules(_pipeline(), text[:4000])
    assert time.monotonic() - start < 5


# ── Changing the open pipeline ────────────────────────────────────────────

def _pipeline():
    return {
        "name": "Orders",
        "steps": [
            {"id": "a", "type": "db_source", "label": "Read orders", "position": {"x": 0, "y": 100},
             "params": {"table": "orders", "connection_id": "c1", "password": "test-only-value"}},
            {"id": "s", "type": "sort", "label": "Sort by id", "params": {"sort_by": ["id"]}, "position": {"x": 350, "y": 100}},
            {"id": "z", "type": "file_sink", "label": "Write file", "params": {"file_path": "output/a.csv"}, "position": {"x": 700, "y": 100}},
        ],
        "connections": [{"from_step": "a", "to_step": "s"}, {"from_step": "s", "to_step": "z"}],
    }


def _order(p):
    nxt = {c["from_step"]: c["to_step"] for c in p["connections"]}
    at = ({s["id"] for s in p["steps"]} - set(nxt.values())).pop()
    kinds = {s["id"]: s["type"] for s in p["steps"]}
    out = [kinds[at]]
    while at in nxt:
        at = nxt[at]
        out.append(kinds[at])
    return out


@pytest.mark.parametrize("text,order", [
    ("add a filter where status = 'paid'", ["db_source", "sort", "filter", "file_sink"]),
    ("add a filter where status = 'paid' after Read orders", ["db_source", "filter", "sort", "file_sink"]),
    ("before the sort step add a filter where qty > 1", ["db_source", "filter", "sort", "file_sink"]),
    ("can you please remove the sort step?", ["db_source", "file_sink"]),
    ("deduplicate by id and then remove the sort", ["db_source", "deduplicate", "file_sink"]),
])
def test_rules_change_the_path(text, order):
    done = edit_with_rules(_pipeline(), text)
    assert not done.unclear
    assert _order(done.pipeline) == order


def test_rules_change_settings_and_leave_the_rest():
    done = edit_with_rules(_pipeline(), "sort by amount desc instead, and save to Excel")
    by = {s["type"]: s["params"] for s in done.pipeline["steps"]}
    assert by["sort"] == {"sort_by": ["amount DESC"]}
    assert by["file_sink"] == {"file_path": "output/result.xlsx"}
    assert by["db_source"] == _pipeline()["steps"][0]["params"]


def test_removing_rows_is_not_removing_a_step():
    done = edit_with_rules(_pipeline(), "remove rows where status = 'cancelled'")
    assert _order(done.pipeline) == ["db_source", "sort", "filter", "file_sink"]


def test_the_model_never_sees_a_secret():
    assert "test-only-value" not in describe_for_model(_pipeline(), "add a filter")


# ── The endpoint ──────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api, "is_ai_available", lambda **_: False)
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api._safe_workspace_id] = lambda: "default"
    return TestClient(app)


def _ask(client, text, pipeline=None):
    message = {"role": "user", "content": text, **({"pipeline": pipeline} if pipeline else {})}
    r = client.post("/api/planner/chat?preview=true", json=[message])
    assert r.status_code == 200, r.text
    return r.json()


def test_an_edit_comes_back_as_a_draft(client):
    got = _ask(client, "can you add a filter where status = 'paid'?", _pipeline())
    assert got["edit"] is True
    assert got["changes"] == ["added \"Filter: status = 'paid'\""]
    assert _order(got["workflow"]) == ["db_source", "sort", "filter", "file_sink"]


def test_a_step_without_its_details_is_asked_for_not_dropped(client):
    got = _ask(client, "Load orders.csv, keep only the good ones, sort, and save as csv")
    by = {s["type"]: s["params"] for s in got["workflow"]["steps"]}
    assert by["filter"]["condition"] == "" and by["sort"]["sort_by"] == []
    assert "did not add" not in got["reply"]

    got = _ask(client, "add a filter step", _pipeline())
    assert _order(got["workflow"]) == ["db_source", "sort", "filter", "file_sink"]

    got = _ask(client, "remove the discounts", _pipeline())
    assert got["workflow"] is None


def test_the_chat_plan_guesses_no_column(client):
    got = _ask(client, "Load orders.csv, calculate daily revenue and save as csv")
    by = {s["type"]: s["params"] for s in got["workflow"]["steps"]}
    assert by["aggregate"] == {"group_by": [], "functions": []}

    got = _ask(client, "Load orders.csv, total amount by region, sort and save as csv")
    assert [s["type"] for s in got["workflow"]["steps"][1:]] == ["aggregate", "sort", "file_sink"]
    assert got["workflow"]["steps"][1]["params"]["group_by"] == ["region"]


def test_removing_identical_rows_really_runs(tmp_path):
    from revoluzen_flow.engine.executor import WorkflowExecutor
    from revoluzen_flow.planner.rule_planner import RulePlanner

    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n1,5\n2,7\n", encoding="utf-8")
    plan = RulePlanner().plan("Load orders.csv, remove duplicates and save as result.csv", ask=True)
    assert "load time" not in plan.notes
    WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(plan.workflow, full_run=True)
    written = next(tmp_path.rglob("result.csv")).read_text(encoding="utf-8").split()
    assert sorted(written) == ["1,5", "2,7", "id,amount"]


def test_only_the_chat_plan_keeps_a_step_without_details():
    from revoluzen_flow.planner.rule_planner import RulePlanner

    plan = RulePlanner().plan("Load orders.csv, sort, and save as csv")
    assert "sort" not in [s.type.value for s in plan.workflow.steps]
    assert "did not add" in plan.notes


def test_an_unclear_edit_changes_nothing(client):
    got = _ask(client, "make it nicer", _pipeline())
    assert got["workflow"] is None
    assert "did not change" in got["reply"]


def test_a_new_pipeline_request_is_not_an_edit(client):
    got = _ask(client, "Build a pipeline that loads other.csv, sorts by id and writes to parquet", _pipeline())
    assert "edit" not in got


def _with_model(client, monkeypatch, answer):
    seen = {}

    async def fake(messages, **_):
        seen["prompt"] = messages[-1]["content"]
        return answer
    monkeypatch.setattr(api, "is_ai_available", lambda **_: True)
    monkeypatch.setattr(api, "ai_generate_pipeline", fake)
    return seen


def test_a_model_edit_keeps_secrets_branches_and_places(client, monkeypatch):
    base = _pipeline()
    base["steps"][1] = {"id": "s", "type": "conditional_split", "label": "Split", "position": {"x": 350, "y": 100},
                        "params": {"conditions": [{"name": "big", "condition": "qty > 5"}]}}
    base["connections"][1]["from_port"] = "big"
    seen = _with_model(client, monkeypatch, {
        "name": "Orders", "explanation": "Kept only paid orders.",
        "steps": [
            {"type": "db_source", "label": "Read orders", "params": {"table": "orders"}},
            {"id": "s", "type": "conditional_split", "label": "Split", "params": base["steps"][1]["params"]},
            {"id": "new1", "type": "filter", "label": "Paid only", "params": {"condition": "status = 'paid'"}},
            {"id": "z", "type": "file_sink", "label": "Write file", "params": {"file_path": "output/a.csv"}},
        ],
        "connections": [{"from_step": 0, "to_step": 1}, {"from_step": 1, "to_step": 2}, {"from_step": 2, "to_step": 3}],
    })
    got = _ask(client, "only keep the paid ones", base)
    assert "test-only-value" not in seen["prompt"]
    steps = {s["label"]: s for s in got["workflow"]["steps"]}
    assert steps["Read orders"]["id"] == "a"
    assert steps["Read orders"]["params"] == base["steps"][0]["params"]
    assert got["changes"] == ['added "Paid only"']
    assert next(c for c in got["workflow"]["connections"] if c["from_step"] == "s")["from_port"] == "big"
    places = [s["position"]["x"] for s in got["workflow"]["steps"]]
    assert len(set(places)) == 4


def test_a_useless_model_answer_falls_back_to_the_rules(client, monkeypatch):
    _with_model(client, monkeypatch, None)
    got = _ask(client, "remove the sort step", _pipeline())
    assert got["ai_powered"] is False
    assert _order(got["workflow"]) == ["db_source", "file_sink"]
    assert "basic rules" in got["reply"]


def test_a_draft_really_runs(tmp_path):
    from revoluzen_flow.engine.executor import WorkflowExecutor
    (tmp_path / "o.csv").write_text("id,cust,amount\n1,a,5\n2,b,9\n3,c,0\n4,d,7\n", encoding="utf-8")
    result = RulePlanner().plan(
        "Load o.csv, keep rows where amount > 1, rename cust to customer, sort by amount highest first, "
        "take first 2 rows, write to top.csv")
    workflow = result.workflow
    assert result.notes == ""
    workflow.steps[0].params["file_path"] = str(tmp_path / "o.csv")
    done = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow, full_run=True)
    assert done.status == "success", [r.error for r in done.step_results.values() if r.error]
    written = next(tmp_path.rglob("top.csv")).read_text(encoding="utf-8").splitlines()
    assert written == ["id,customer,amount", "2,b,9", "4,d,7"]


def test_duplicates_go_before_the_total():
    from revoluzen_flow.planner.edit_draft import edit_with_rules

    pipeline = {"name": "p", "steps": [
        {"id": "a", "type": "csv_source", "label": "Read", "params": {}},
        {"id": "g", "type": "aggregate", "label": "Aggregate by region", "params": {}},
        {"id": "o", "type": "file_sink", "label": "Out", "params": {}},
    ], "connections": [{"from_step": "a", "to_step": "g"}, {"from_step": "g", "to_step": "o"}]}
    for text, kind in (("also remove duplicates", "transform"), ("keep only distinct rows", "transform"), ("dedupe by id", "deduplicate")):
        done = edit_with_rules(pipeline, text)
        assert done.unclear == [], text
        new = next(s for s in done.pipeline["steps"] if s["type"] == kind)
        lines = {(c["from_step"], c["to_step"]) for c in done.pipeline["connections"]}
        assert lines == {("a", new["id"]), (new["id"], "g"), ("g", "o")}


def test_a_file_name_is_never_corrected():
    from revoluzen_flow.planner.request_parts import tidy

    assert tidy("load dupes.csv from data/exel and remove dupes") == "load dupes.csv from data/exel and remove duplicates"


@pytest.mark.parametrize("said,gone", [
    ("remove the limit step", "First 2 rows"),
    ("remove the duplicates step", "Remove identical rows"),
    ("remove the total step", "Aggregate by region"),
])
def test_a_step_is_found_by_the_word_people_use_for_it(said, gone):
    steps = [
        {"id": "a", "type": "csv_source", "label": "Read orders.csv", "params": {"file_path": "orders.csv"}},
        {"id": "b", "type": "transform", "label": "Remove identical rows", "params": {"expression": "SELECT DISTINCT * FROM source_table"}},
        {"id": "c", "type": "aggregate", "label": "Aggregate by region", "params": {"group_by": ["region"], "functions": []}},
        {"id": "d", "type": "sample", "label": "First 2 rows", "params": {"method": "first", "count": 2}},
        {"id": "e", "type": "file_sink", "label": "Write out.csv", "params": {"file_path": "out.csv"}},
    ]
    lines = [{"from_step": x, "to_step": y} for x, y in zip("abcd", "bcde")]
    from revoluzen_flow.planner.edit_draft import edit_with_rules

    done = edit_with_rules({"name": "p", "steps": steps, "connections": lines}, said)
    assert not done.unclear
    assert gone not in [s["label"] for s in done.pipeline["steps"]] and len(done.pipeline["steps"]) == 4
