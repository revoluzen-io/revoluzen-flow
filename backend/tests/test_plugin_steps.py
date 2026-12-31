"""A plugin can add a step that pipelines use.

It loaded before, but no pipeline could be saved with it, and the list of steps
on the canvas failed (fixed 2026-12-31).
"""

import copy
import json

import duckdb
import pytest

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir import node_metadata, schema
from revoluzen_flow.ir.preflight import preflight_workflow
from revoluzen_flow.ir.schema import Step, StepType, Workflow
from revoluzen_flow.nodes.registry import _REGISTRY, NodeRegistry, get_registry
from revoluzen_flow.plugins import PluginManager

CODE = '''
from revoluzen_flow.nodes.base import BaseNode


class Numbers(BaseNode):
    display_name = "Numbers"
    category = "source"

    def execute(self, ctx):
        return ctx.conn.sql("SELECT range AS n FROM range(5)")


class Double(BaseNode):
    display_name = "Double"
    category = "transform"

    def execute(self, ctx):
        return ctx.get_input(self.params["_input_step_ids"][0]).project("n * 2 AS n")

    @staticmethod
    def param_schema():
        return [{"name": "note", "type": "text", "label": "Note"}]


class Send(BaseNode):
    display_name = "Send"
    category = "output"
    sent = []

    def execute(self, ctx):
        rows = ctx.get_input(self.params["_input_step_ids"][0])
        Send.sent.append(rows.fetchall())
        return rows
'''


def write_plugin(folder, name, steps, code=CODE):
    (folder / name / "nodes").mkdir(parents=True)
    (folder / name / "nodes" / "steps.py").write_text(code, encoding="utf-8")
    (folder / name / "manifest.json").write_text(json.dumps({
        "id": name, "name": name,
        "nodes": [{"module": "nodes.steps", "class": c, "step_type": t} for c, t in steps]}), encoding="utf-8")


@pytest.fixture
def plugins(tmp_path):
    get_registry()
    kept = [(d, dict(d)) for d in (_REGISTRY, schema._PLUGIN_STEP_TYPES, node_metadata._CONTRACTS,
                                   node_metadata.SIDE_EFFECT_CLASS)]
    yield tmp_path
    for d, before in kept:
        d.clear()
        d.update(before)


STEPS = [("Numbers", "my_numbers"), ("Double", "my_double"), ("Send", "my_send")]


@pytest.fixture
def loaded(plugins):
    write_plugin(plugins, "maths", STEPS)
    manager = PluginManager(str(plugins))
    assert manager.load_all()["nodes"] == 3
    return manager


def pipeline(*types):
    return Workflow(name="p", steps=[{"id": f"s{i}", "type": t} for i, t in enumerate(types)],
                    connections=[{"from_step": f"s{i}", "to_step": f"s{i + 1}"} for i in range(len(types) - 1)])


def test_a_pipeline_with_plugin_steps_is_saved_read_and_run(loaded, tmp_path):
    text = pipeline("my_numbers", "my_double").model_dump_json()
    workflow = Workflow.model_validate_json(text)
    assert workflow.steps[1].type.value == "my_double"
    assert '"my_double"' in workflow.model_dump_json()
    assert workflow.model_dump(mode="json")["steps"][1]["type"] == "my_double"
    assert copy.deepcopy(workflow).steps[1].type is workflow.steps[1].type

    result = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow)
    assert result.status == "success"
    assert [r["n"] for r in result.step_results["s1"].sample_data] == [0, 2, 4, 6, 8]


def test_the_checks_know_a_plugin_source_needs_no_input(loaded):
    assert [f for f in preflight_workflow(pipeline("my_numbers", "my_double")) if f["severity"] == "error"] == []
    assert any(f["code"] == "transform_without_input"
               for f in preflight_workflow(pipeline("my_double", "my_double")))


def test_a_sample_run_does_not_send(loaded, tmp_path):
    send = NodeRegistry.get(StepType("my_send"))
    executor = WorkflowExecutor(data_dir=str(tmp_path))
    executor.execute_workflow(pipeline("my_numbers", "my_send"), preview_mode=True)
    assert send.sent == []
    executor = WorkflowExecutor(data_dir=str(tmp_path))
    executor.execute_workflow(pipeline("my_numbers", "my_send"))
    assert len(send.sent) == 1


def test_the_list_of_steps_has_them_and_flows_own_list_does_not(loaded):
    assert {"my_numbers", "my_double", "my_send"} <= {t["type"] for t in NodeRegistry.all_types()}
    assert "my_double" not in {t.value for t in StepType}


def test_two_plugins_with_the_same_file_name(plugins):
    write_plugin(plugins, "one", [("Double", "one_double")])
    write_plugin(plugins, "two", [("Double", "two_double")], CODE.replace("n * 2", "n * 3"))
    PluginManager(str(plugins)).load_all()
    for name, wanted in (("one_double", 8), ("two_double", 12)):
        ctx_conn = duckdb.connect()
        from revoluzen_flow.nodes.base import ExecutionContext
        ctx = ExecutionContext(ctx_conn)
        ctx.set_result("in", ctx_conn.sql("SELECT 4 AS n"))
        assert NodeRegistry.get(StepType(name))({"_input_step_ids": ["in"]}).execute(ctx).fetchall() == [(wanted,)]


def test_a_plugin_can_still_replace_one_of_flows_steps(plugins):
    write_plugin(plugins, "own", [("Double", "filter")])
    PluginManager(str(plugins)).load_all()
    get_registry()
    assert NodeRegistry.get(StepType.FILTER).display_name == "Double"
    assert not schema.is_plugin_step_type(StepType.FILTER)


@pytest.mark.parametrize("steps, says", [
    ([("Double", "My Step")], "small letters"),
    ([("Nothing", "my_step")], "class Nothing is not in"),
    ([("BaseNode", "")], "needs module, class and step_type"),
])
def test_a_step_that_cannot_load_says_why(plugins, steps, says):
    write_plugin(plugins, "bad", steps)
    manager = PluginManager(str(plugins))
    assert manager.load_all()["nodes"] == 0
    assert says in manager.list_plugins()[0]["error"]


def test_a_type_that_no_plugin_added_is_still_refused(plugins):
    with pytest.raises(ValueError):
        Step(type="not_a_step")


def test_the_scaffold_works(plugins, tmp_path):
    files = PluginManager(str(plugins)).get_scaffold()
    (plugins / "mine" / "nodes").mkdir(parents=True)
    (plugins / "mine" / "manifest.json").write_text(json.dumps(files["manifest.json"]), encoding="utf-8")
    (plugins / "mine" / "nodes" / "my_node.py").write_text(files["nodes/my_node.py"], encoding="utf-8")
    manager = PluginManager(str(plugins))
    assert manager.load_all()["nodes"] == 1, manager.list_plugins()
    result = WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(
        pipeline("my_custom_node"))
    assert result.step_results["s0"].sample_data == [{"message": "hello"}]


def test_the_real_app_loads_a_plugin_and_saves_a_pipeline(plugins, tmp_path_factory, monkeypatch):
    """Through the server: started with the plugin in its data folder."""
    from fastapi.testclient import TestClient

    data = tmp_path_factory.mktemp("data")
    write_plugin(data / "plugins", "maths", STEPS)
    monkeypatch.setenv("REVOLUZEN_FLOW_DATA_DIR", str(data))
    monkeypatch.setenv("REVOLUZEN_FLOW_DISABLE_RAG", "1")
    from revoluzen_flow.main import app, app_state

    with TestClient(app):
        store = app_state["workflow_store"]
        saved = pipeline("my_numbers", "my_double")
        store.save(saved)
        assert store.get(saved.id).workflow.steps[1].type.value == "my_double"
        assert app_state["plugin_manager"].list_plugins()[0]["loaded"]
