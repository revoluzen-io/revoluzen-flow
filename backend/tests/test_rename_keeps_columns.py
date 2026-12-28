"""Rename keeps the other columns when told to, and AI always tells it to.

A Rename saved before the setting existed must run exactly as it did.
"""

from __future__ import annotations

import csv

import duckdb
import pytest

from revoluzen_flow.ai.embedded import auto_fill_config
from revoluzen_flow.ai.tools.modify_pipeline_step import _apply_op
from revoluzen_flow.compile.sql_preview import _compile_rename
from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import NodePosition, Step, StepConnection, StepType, Workflow
from revoluzen_flow.planner.ir_from_json import planner_json_to_ir


def _run(tmp_path, rename_params):
    (tmp_path / "in.csv").write_text("id,name,amount\n1,alpha,10\n2,beta,20\n", encoding="utf-8")
    out = tmp_path / "out.csv"
    steps = [
        ("src", StepType.CSV_SOURCE, {"file_path": str(tmp_path / "in.csv")}),
        ("rn", StepType.RENAME, rename_params),
        ("snk", StepType.CSV_SINK, {"file_path": str(out)}),
    ]
    workflow = Workflow(
        id="w", name="w",
        steps=[Step(id=i, type=t, label=i, params=p, position=NodePosition(x=0, y=0)) for i, t, p in steps],
        connections=[StepConnection(from_step="src", to_step="rn"), StepConnection(from_step="rn", to_step="snk")],
    )
    result = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow, full_run=True)
    rows = list(csv.reader(out.open(encoding="utf-8"))) if out.exists() else None
    return result, rows


def test_a_saved_rename_without_the_setting_runs_as_before(tmp_path):
    _, rows = _run(tmp_path, {"mappings": {"amount": "total"}})
    assert rows == [["total"], ["10"], ["20"]]


def test_keeping_the_others_renames_in_place(tmp_path):
    _, rows = _run(tmp_path, {"mappings": {"name": "label"}, "keep_unmapped": True})
    assert rows == [["id", "label", "amount"], ["1", "alpha", "10"], ["2", "beta", "20"]]


def test_two_columns_can_swap_names(tmp_path):
    _, rows = _run(tmp_path, {"mappings": {"id": "amount", "amount": "id"}, "keep_unmapped": True})
    assert rows[:2] == [["amount", "name", "id"], ["1", "alpha", "10"]]


@pytest.mark.parametrize("mappings, said", [
    ({"amount": "ID"}, "two columns the same name"),
    ({"amout": "total"}, "amout"),
])
def test_a_name_clash_or_unknown_column_stops_the_run_and_says_why(tmp_path, mappings, said):
    result, rows = _run(tmp_path, {"mappings": mappings, "keep_unmapped": True})
    assert rows is None
    assert said in str(result)


def test_the_sql_preview_matches_the_step():
    con = duckdb.connect()
    con.execute("CREATE TABLE t AS SELECT 1 AS id, 'a' AS name, 5 AS amount")
    kept = _compile_rename({"params": {"mappings": {"name": "label"}, "keep_unmapped": True}}, "t")
    assert con.sql(kept).columns == ["id", "label", "amount"]
    assert con.sql(_compile_rename({"params": {"mappings": {"name": "label"}}}, "t")).columns == ["label"]


def test_every_way_ai_adds_a_rename_keeps_the_other_columns():
    step = {"type": "rename", "params": {"mappings": {"a": "b"}}}
    drafted = planner_json_to_ir({"steps": [step]})["steps"][0]
    inserted = _apply_op({"steps": [{"id": "s1", "type": "csv_source"}]}, "insert",
                         {"after_step_id": "s1", "step": dict(step)})["steps"][1]
    filled = auto_fill_config("rename", [{"name": "Order Id"}, {"name": "amount"}])
    assert drafted["params"]["keep_unmapped"] is True
    assert inserted["params"]["keep_unmapped"] is True
    assert filled["params"]["keep_unmapped"] is True


def test_a_draft_that_asks_to_drop_the_others_does():
    step = {"type": "rename", "params": {"mappings": {"a": "b"}, "keep_unmapped": False}}
    assert planner_json_to_ir({"steps": [step]})["steps"][0]["params"]["keep_unmapped"] is False


def test_changing_a_saved_rename_does_not_turn_the_setting_on():
    ir = {"steps": [{"id": "r", "type": "rename", "params": {"mappings": {"a": "b"}}}]}
    after = _apply_op(ir, "reconfigure", {"step_id": "r", "params": {"mappings": {"a": "c"}}})
    assert after["steps"][0]["params"] == {"mappings": {"a": "c"}}
