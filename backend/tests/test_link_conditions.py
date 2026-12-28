"""On Failure and Always links: what is saved is what the run does.

The editor always let people set a condition on a link, but the server had no
field for it. It was lost on every save, and a step behind an On Failure link
ran when the step before it worked and never when it failed.
"""
from __future__ import annotations

import csv
import time
from types import SimpleNamespace

import pytest

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import StepConnection, Workflow
from revoluzen_flow.ir.versioning import definition_hash

BAD = "no_such_column = 1"


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("REVOLUZEN_FLOW_DATA_DIR", str(tmp_path))
    from revoluzen_flow.main import app_state
    monkeypatch.setitem(app_state, "data_dir", str(tmp_path))


def _wf(tmp_path, steps, links):
    """``steps``: id -> filter condition, or a whole step. A ``read`` step with
    two rows always comes first. ``links``: (from, to) or (from, to, condition)."""
    src = tmp_path / "in.csv"
    with open(src, "w", newline="") as f:
        csv.writer(f).writerows([["id"], ["1"], ["2"]])
    out = [{"id": "read", "label": "Read", "type": "csv_source", "params": {"file_path": str(src)}}]
    for sid, spec in steps.items():
        out.append({"id": sid, "label": sid.title(), "type": "filter", "params": {"condition": spec}}
                   if isinstance(spec, str) else {"id": sid, "label": sid.title(), **spec})
    return Workflow.model_validate({
        "id": "wf-links", "name": "Links", "steps": out,
        "connections": [{"from_step": x[0], "to_step": x[1], **({"condition": x[2]} if len(x) > 2 else {})}
                        for x in links],
    })


def _run(wf, tmp_path, **kw):
    return WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(wf, full_run=True, **kw)


def _status(result):
    return {k: v.status for k, v in result.step_results.items()}


# ── saving ──

def test_a_condition_survives_save_and_read_back():
    link = StepConnection(from_step="a", to_step="b", from_port="true", condition="failure")
    assert link.model_dump()["condition"] == "failure"
    assert StepConnection.model_validate_json(link.model_dump_json()) == link


@pytest.mark.parametrize("old", [None, "", "success", "completion", "Completion", "amount > 100"])
def test_old_words_mean_a_plain_link(old):
    assert StepConnection(from_step="a", to_step="b", condition=old).condition == "success"


def test_a_plain_link_is_written_as_before():
    assert StepConnection(from_step="a", to_step="b").model_dump() == {
        "from_step": "a", "to_step": "b", "from_port": "output", "to_port": "input", "alias": None}


def test_only_a_real_condition_changes_the_published_hash(tmp_path):
    plain = _wf(tmp_path, {"work": "1=1"}, [("read", "work")])
    old = _wf(tmp_path, {"work": "1=1"}, [("read", "work", "completion")])
    failure = _wf(tmp_path, {"work": "1=1"}, [("read", "work", "failure")])
    assert definition_hash(plain) == definition_hash(old) != definition_hash(failure)


def test_the_change_list_names_a_changed_condition():
    from revoluzen_flow.ir.plan_diff import _connection_key, _edge_entry
    before, after = (StepConnection(from_step="a", to_step="b", condition=c) for c in ("success", "always"))
    assert _connection_key(before) != _connection_key(after)
    assert _edge_entry(_connection_key(after))["condition"] == "always"
    assert "condition" not in _edge_entry(_connection_key(before))


# ── nothing failed ──

def test_an_on_failure_step_is_not_needed_when_the_step_worked(tmp_path):
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1", "later": "1=1", "load": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("alert", "later"), ("work", "load")])
    result = _run(wf, tmp_path)
    assert result.status == "success"
    assert _status(result) == {"read": "success", "work": "success", "alert": "skipped",
                               "later": "skipped", "load": "success"}
    assert result.step_results["alert"].error == "Not needed: this step runs only when 'Work' fails"


def test_always_gets_the_rows_when_the_step_worked(tmp_path):
    wf = _wf(tmp_path, {"work": "id = 1", "after": "1=1"}, [("read", "work"), ("work", "after", "always")])
    result = _run(wf, tmp_path)
    assert result.step_results["after"].columns == ["id"]
    assert result.step_results["after"].row_count == 1


# ── a step failed ──

def test_on_failure_gets_one_row_about_the_failure(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "alert": "step = 'Work'", "later": "1=1", "load": "1=1"},
             [("read", "work"), ("work", "load"), ("work", "alert", "failure"), ("alert", "later")])
    result = _run(wf, tmp_path, run_id="run-1")
    # The run still failed: alerts go out and read positions do not move.
    assert result.status == "error"
    assert _status(result) == {"read": "success", "work": "error", "alert": "success", "later": "success"}
    row = result.step_results["later"].sample_data[0]
    assert (row["step"], row["step_id"], row["pipeline"]) == ("Work", "work", "Links")
    assert "no_such_column" in row["error"]
    assert row["run_id"] == "run-1"


def test_without_conditions_a_failure_stops_everything_as_before(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "after": "1=1", "other": "1=1"},
             [("read", "work"), ("work", "after"), ("read", "other")])
    result = _run(wf, tmp_path)
    assert result.status == "error"
    assert "after" not in result.step_results


def test_steps_off_the_failure_path_do_not_run(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "alert": "1=1", "other": "1=1", "last": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("read", "other"), ("other", "last")])
    status = _status(_run(wf, tmp_path))
    assert status["alert"] == "success"
    assert "last" not in status


def test_any_one_failure_starts_a_shared_alert(tmp_path):
    wf = _wf(tmp_path, {"first": "1=1", "second": BAD, "alert": "1=1"},
             [("read", "first"), ("first", "second"),
              ("first", "alert", "failure"), ("second", "alert", "failure")])
    result = _run(wf, tmp_path)
    assert result.step_results["alert"].status == "success"
    assert [r["step"] for r in result.step_results["alert"].sample_data] == ["Second"]


def test_a_failure_step_that_fails_has_its_own_failure_link(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "alert": BAD, "backup": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("alert", "backup", "failure")])
    result = _run(wf, tmp_path)
    assert _status(result) == {"read": "success", "work": "error", "alert": "error", "backup": "success"}
    assert result.step_results["backup"].sample_data[0]["step"] == "Alert"


def test_a_step_that_also_needs_rows_that_never_came_does_not_run(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "load": "1=1", "alert": "1=1", "final": "1=1"},
             [("read", "work"), ("work", "load"), ("work", "alert", "failure"),
              ("load", "final"), ("alert", "final")])
    assert "final" not in _status(_run(wf, tmp_path))


def test_a_step_set_to_continue_still_fires_its_failure_link(tmp_path):
    wf = _wf(tmp_path, {"work": {"type": "filter", "params": {"condition": BAD, "_settings": {"on_error": "continue"}}},
                        "alert": "1=1", "load": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("work", "load")])
    result = _run(wf, tmp_path)
    assert result.status == "success"
    assert result.step_results["alert"].sample_data[0]["step"] == "Work"
    assert result.step_results["load"].row_count == 0


def test_a_quoted_error_message_is_safe(tmp_path):
    wf = _wf(tmp_path, {"work": "id = 'it''s; DROP TABLE x' AND nope = 1", "alert": "1=1"},
             [("read", "work"), ("work", "alert", "failure")])
    assert _run(wf, tmp_path).step_results["alert"].row_count == 1


@pytest.mark.parametrize("gives_up,status", [("fail", "error"), ("skip", "success")])
def test_a_retry_step_that_gives_up_fires_its_failure_link(tmp_path, gives_up, status):
    retry = {"type": "retry_handler", "params": {"max_retries": 1, "delay_seconds": 0, "on_exhausted": gives_up}}
    wf = _wf(tmp_path, {"work": BAD, "again": retry, "alert": "1=1", "load": "1=1"},
             [("read", "work"), ("work", "again"), ("again", "alert", "failure"), ("again", "load")])
    result = _run(wf, tmp_path)
    assert result.status == status
    row = result.step_results["alert"].sample_data[0]
    assert row["step"] == "Again" and "no_such_column" in row["error"]
    assert ("load" in result.step_results) == (gives_up == "skip")


def test_a_run_past_its_time_limit_starts_nothing_more(tmp_path, monkeypatch):
    from revoluzen_flow.nodes import control_extras

    def ends_after_the_limit(*_args, **_kwargs):
        time.sleep(3.5)
        raise RuntimeError("stopped")

    monkeypatch.setattr(control_extras, "_fill_placeholders", ends_after_the_limit)
    slow = {"type": "execute_sql_task", "params": {"sql": "SELECT 1"}}
    wf = _wf(tmp_path, {"slow": slow, "alert": "1=1"}, [("read", "slow"), ("slow", "alert", "failure")])
    result = _run(wf, tmp_path, time_limit_seconds=3)
    assert result.stopped_by_time_limit is True
    assert _status(result) == {"read": "success", "slow": "error"}


def test_a_failure_link_after_a_branch_reads_the_failure(tmp_path):
    split = {"type": "if_condition", "params": {"condition": BAD}}
    wf = _wf(tmp_path, {"split": split, "alert": "1=1", "always": "1=1"},
             [("read", "split"), ("split", "alert", "failure"), ("split", "always", "always")])
    for link in wf.connections[1:]:
        link.from_port = "true"
    result = _run(wf, tmp_path)
    for sid in ("alert", "always"):
        assert result.step_results[sid].sample_data[0]["step"] == "Split"


# ── destinations ──

def _sink(tmp_path, name):
    return {"type": "csv_sink", "params": {"file_path": str(tmp_path / name)}}


def test_an_always_link_never_writes_the_error_over_the_data(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "tidy": "1=1", "save": _sink(tmp_path, "a.csv"), "save2": _sink(tmp_path, "b.csv")},
             [("read", "work"), ("work", "save", "always"), ("work", "tidy", "always"), ("tidy", "save2")])
    result = _run(wf, tmp_path)
    assert result.step_results["tidy"].status == "success"
    for sid in ("save", "save2"):
        assert result.step_results[sid].status == "skipped"
        assert "no rows to write" in result.step_results[sid].error
    assert not list(tmp_path.rglob("a.csv")) and not list(tmp_path.rglob("b.csv"))


def test_an_on_failure_link_can_write_an_error_log(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "log": _sink(tmp_path, "errors.csv")},
             [("read", "work"), ("work", "log", "failure")])
    result = _run(wf, tmp_path)
    assert result.step_results["log"].status == "success", result.step_results["log"].error
    assert "no_such_column" in next(tmp_path.rglob("errors.csv")).read_text(encoding="utf-8")


# ── running again ──

def test_a_resumed_run_does_not_reuse_the_failure_steps(tmp_path):
    broken = _wf(tmp_path, {"work": BAD, "after": "1=1"}, [("read", "work"), ("work", "after", "always")])
    ex = WorkflowExecutor(data_dir=str(tmp_path))
    first = ex.execute_workflow(broken, full_run=True, run_id="run-1")
    assert "error" in first.step_results["after"].columns
    again = ex.execute_workflow_resume(broken, "run-1")
    assert _status(again) == {"read": "success", "work": "error", "after": "success"}
    assert again.step_results["after"].sample_data[0]["run_id"] != "run-1"


# ── a Sample run, and one step at a time ──

def test_a_sample_run_follows_the_links_with_the_real_error(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "alert": "1=1", "load": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("work", "load")])
    result = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(wf, preview_mode=True, sample_row_limit=10)
    assert _status(result) == {"read": "success", "work": "error", "alert": "success"}
    assert "no_such_column" in result.step_results["alert"].sample_data[0]["error"]


def test_testing_an_on_failure_step_shows_an_example_row(tmp_path):
    wf = _wf(tmp_path, {"work": BAD, "alert": "step = 'Work'"}, [("read", "work"), ("work", "alert", "failure")])
    ex = WorkflowExecutor(data_dir=str(tmp_path))
    result = ex.execute_step(wf, "alert")
    assert result.status == "success", result.error
    assert result.sample_data[0]["error"] == "Example: the error message"
    columns = [c["name"] for c in ex.get_step_input_schema(wf, "alert")["inputs"][0]["schema"]["columns"]]
    assert columns == ["step", "step_id", "error", "error_type", "pipeline", "run_id", "failed_at"]


def test_a_real_rerun_of_an_on_failure_step_sends_nothing(tmp_path):
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1", "later": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("alert", "later")])
    ex = WorkflowExecutor(data_dir=str(tmp_path))
    assert ex.execute_step_resume(wf, "alert").status == "skipped"
    assert ex.execute_step_resume(wf, "later").status == "skipped"


# ── exports, contracts, the run page ──

def test_the_live_progress_engine_refuses_it(tmp_path):
    from revoluzen_flow.engine.realtime import RealtimeExecutor
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1"}, [("read", "work"), ("work", "alert", "failure")])
    result = RealtimeExecutor(data_dir=str(tmp_path)).execute_workflow(wf)
    assert result.status == "error" and "'Work'" in result.step_results["validation"].error


def test_sql_export_marks_the_step_instead_of_joining_it_in(tmp_path):
    from revoluzen_flow.compile.sql_preview import compile_workflow_to_sql
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1"}, [("read", "work"), ("work", "alert", "failure")])
    done = compile_workflow_to_sql(wf.model_dump(mode="json"))
    assert [b["id"] for b in done.boundary_steps] == ["alert"]


def test_templates_and_drafts_keep_the_condition():
    from revoluzen_flow.planner.ir_from_json import planner_json_to_ir
    draft = {"name": "x", "steps": [{"id": "a", "type": "filter"}, {"id": "b", "type": "filter"}],
             "connections": [{"from_step": "a", "to_step": "b", "condition": "failure"}]}
    assert planner_json_to_ir(draft)["connections"][0]["condition"] == "failure"


def test_failure_only_steps_are_left_out_of_a_contract(tmp_path):
    from revoluzen_flow.engine.link_conditions import failure_only_steps
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1", "later": "1=1", "both": "1=1"},
             [("read", "work"), ("work", "alert", "failure"), ("alert", "later"), ("later", "both"), ("work", "both")])
    assert failure_only_steps(wf) == {"alert", "later"}


def test_the_run_page_shows_the_failure_row_as_the_input():
    from revoluzen_flow.api.execution import _failure_input
    from revoluzen_flow.monitoring.store import StepLog
    log = StepLog(step_id="work", step_name="Work", status="error", error_message="boom")
    exe = SimpleNamespace(id="run-1", step_logs=[log])
    assert _failure_input(exe, "work")["sample_rows"][0]["error"] == "boom"
    log.status = "success"
    assert _failure_input(exe, "work") is None


def test_templates_keep_the_name_given_to_an_input(tmp_path):
    """The name a SQL step uses for an input; without it the step's SQL fails."""
    from revoluzen_flow.api.templates import _template_to_workflow
    from revoluzen_flow.marketplace import MarketplaceStore
    wf = _wf(tmp_path, {"work": "1=1"}, [("read", "work")])
    wf.connections[0].alias = "orders"
    published = {}
    shelf = object.__new__(MarketplaceStore)
    shelf.publish = lambda **template: published.update(template) or published
    shelf.publish_from_workflow(wf)
    assert published["connections"][0]["alias"] == "orders"
    assert _template_to_workflow(published).connections[0].alias == "orders"


def _preview(wf, node_id):
    from revoluzen_flow.api.workflows import _run_wrangler_preview
    return _run_wrangler_preview(workflow=wf, node_id=node_id, steps_override=[], sample_rows=10)


def test_a_wrangler_behind_an_on_failure_link_previews_the_example_row(tmp_path):
    recipe = {"type": "data_wrangler", "params": {"steps": []}}
    wf = _wf(tmp_path, {"work": BAD, "tidy": recipe}, [("read", "work"), ("work", "tidy", "failure")])
    shown = _preview(wf, "tidy")
    assert shown["predecessor_id"] == "work"
    assert "Example: the error message" in repr(shown)


def test_a_wrangler_later_on_the_failure_path_previews_it_too(tmp_path):
    recipe = {"type": "data_wrangler", "params": {"steps": []}}
    wf = _wf(tmp_path, {"work": "1=1", "alert": "1=1", "tidy": recipe},
             [("read", "work"), ("work", "alert", "failure"), ("alert", "tidy")])
    assert "Example: the error message" in repr(_preview(wf, "tidy"))


def test_a_wrangler_behind_a_plain_link_previews_the_rows(tmp_path):
    recipe = {"type": "data_wrangler", "params": {"steps": []}}
    wf = _wf(tmp_path, {"work": "1=1", "tidy": recipe}, [("read", "work"), ("work", "tidy")])
    shown = repr(_preview(wf, "tidy"))
    assert "Example" not in shown and "'id'" in shown
