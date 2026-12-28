"""A database Source reads a query, a table or a procedure. The checks before a
run ask for the one that the step uses (2026-12-25: they always asked for a query,
so a step that picks a table was refused)."""

import pytest

from revoluzen_flow.intelligence.pre_validator import PreValidator
from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.ir.validator import validate_workflow


def _workflow(params):
    return Workflow.model_validate(
        {"name": "w", "steps": [{"id": "a", "type": "db_source", "label": "a", "params": params}], "connections": []})


def _asked_for(params, tmp_path):
    w = _workflow(params)
    first = [e.message for e in validate_workflow(w) if "requires" in e.message]
    second = [c.message for c in PreValidator(data_dir=str(tmp_path))._check_param_completeness(w) if not c.passed]
    return first, second


@pytest.mark.parametrize("params", [
    {"query": "SELECT 1"},
    {"source_mode": "query", "query": "SELECT 1"},
    {"source_mode": "table", "schema": "dbo", "table": "orders"},
    {"source_mode": "procedure", "procedure": "dbo.refresh"},
])
def test_nothing_is_missing(params, tmp_path):
    assert _asked_for(params, tmp_path) == ([], [])


@pytest.mark.parametrize("params, name", [
    ({}, "query"),
    ({"source_mode": "table"}, "table"),
    ({"source_mode": "table", "table": " ", "query": "SELECT 1"}, "table"),
    ({"source_mode": "procedure"}, "procedure"),
])
def test_the_missing_setting_is_named(params, name, tmp_path):
    first, second = _asked_for(params, tmp_path)
    assert first and f"'{name}'" in first[0]
    if params.get(name) != " ":
        assert second and f"'{name}'" in second[0]