"""Change a pipeline that is already there: "add a filter where status = 'paid'".

The chat used to send only the sentence, so the planner looked for a data
source in it, found none and asked for one. The open pipeline now travels with
the request. Nothing here saves: the changed pipeline goes back as a draft the
person reviews and applies, and Undo on the canvas takes it back.

Without an AI model, :func:`edit_with_rules` makes the changes it can read and
names the ones it can't. With a model, :func:`describe_for_model` puts the
pipeline in the request, without its secrets, and :func:`merge_model_edit`
puts back what was left out, so a model can't lose a setting it never saw.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from revoluzen_flow.ai.sanitize import DENY_FIELD_PATTERN, sanitize_for_llm

from .request_parts import clauses, open_step, read_clause, read_output_file, tidy, to_condition, without_politeness

_FILE_SINKS = {"output", "file_sink", "csv_sink", "json_sink", "excel_sink"}
_REDACTED = "[REDACTED"
_ANCHOR_RE = re.compile(
    r"[\s,]*\b(?P<side>after|before)\s+(?:the\s+)?(?P<name>[\w .:'\"-]+?)(?:\s+(?:step|node|activity))?$", re.IGNORECASE)
_LEADING_ANCHOR_RE = re.compile(
    r"^(?P<side>after|before)\s+(?:the\s+)?(?P<name>[\w .:'\"-]+?)(?:\s+(?:step|node|activity))?\s*,?\s+(?=(?:add|insert|put|include)\b)", re.IGNORECASE)
_REMOVE_RE = re.compile(
    r"^(?:removes?|deletes?|drops?)\s+(?:the\s+)?(?P<name>[\w .:'\"-]+?)(?P<kind>\s+(?:step|node|activity))?$", re.IGNORECASE)
_CHANGE_FILTER_RE = re.compile(
    r"^(?:changes?|updates?|sets?|makes?|modify|modifies)\s+(?:the\s+)?filter(?:\s+(?:step|condition|node))?\s+(?:to|so\s+that|=)\s+(?P<rest>.+)$", re.IGNORECASE)
_INSTEAD_RE = re.compile(r"\s+instead\b.*$", re.IGNORECASE)
_WORDS = {"dedup": "deduplicate", "dedupe": "deduplicate", "group": "aggregate", "sql": "transform"}
# Said for a step whose name and type both use another word.
_SAID_FOR = {"limit": "sample", "first rows": "sample", "top": "sample", "total": "aggregate", "totals": "aggregate",
             "sum": "aggregate", "convert": "typecast", "change type": "typecast", "add column": "derived_column",
             "new column": "derived_column"}


@dataclass
class Edit:
    pipeline: dict[str, Any]
    changes: list[str] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)


def _find(steps: list[dict], name: str) -> dict | None:
    """The step a person means: by its name first, then by its type."""
    wanted = name.strip(" '\".").lower()
    if not wanted:
        return None
    wanted = _WORDS.get(wanted, wanted)
    by_label = [s for s in steps if str(s.get("label") or "").lower() == wanted]
    if not by_label:
        by_label = [s for s in steps if wanted in str(s.get("label") or "").lower()]
    if not by_label:
        kind = wanted.replace(" ", "_")
        by_label = [s for s in steps if str(s.get("type")) == kind or kind in str(s.get("type")).split("_")]
    if not by_label and wanted in _SAID_FOR:
        by_label = [s for s in steps if str(s.get("type")) == _SAID_FOR[wanted]]
    if not by_label and "duplicate" in wanted:
        by_label = [s for s in steps if s.get("type") == "deduplicate" or s.get("label") == "Remove identical rows"]
    return by_label[-1] if by_label else None


def _is_sink(step: dict) -> bool:
    kind = str(step.get("type"))
    return kind in ("output", "destination", "pipeline_output") or kind.endswith("_sink")


def _place(pipeline: dict, op: dict, side: str, anchor: dict | None) -> str | None:
    """Put a new step on the path. Returns why not, or None when it is in."""
    steps, links = pipeline["steps"], pipeline["connections"]
    if anchor is None:
        sinks = [s for s in steps if _is_sink(s)]
        totals = [s for s in steps if s.get("type") == "aggregate"]
        removes_rows = op["type"] == "deduplicate" or op["label"] == "Remove identical rows"
        if removes_rows and len(totals) == 1:
            # After the total there is one row per group, so it would do nothing.
            side, anchor = "before", totals[0]
        elif len(sinks) > 1:
            return "this pipeline writes to more than one place, so say which step it goes after"
        elif sinks:
            side, anchor = "before", sinks[0]
        else:
            leaves = [s for s in steps if not any(c["from_step"] == s["id"] for c in links)]
            if len(leaves) != 1:
                return "this pipeline has more than one end, so say which step it goes after"
            side, anchor = "after", leaves[0]
    around = [c for c in links if c["to_step" if side == "before" else "from_step"] == anchor["id"]]
    if len(around) > 1:
        return f'"{anchor.get("label")}" has more than one line on that side, so add this step on the canvas'
    if side == "after" and _is_sink(anchor):
        return f'"{anchor.get("label")}" is where the pipeline ends'
    if side == "before" and not around:
        return f'nothing feeds "{anchor.get("label")}" yet'

    x = float((anchor.get("position") or {}).get("x") or 0) + (0 if side == "before" else 350)
    y = float((anchor.get("position") or {}).get("y") or 100)
    for s in steps:
        pos = s.setdefault("position", {"x": 0, "y": 100})
        if float(pos.get("x") or 0) >= x:
            pos["x"] = float(pos.get("x") or 0) + 350
    new = {"id": uuid.uuid4().hex[:8], "type": op["type"], "label": op["label"], "params": op["params"],
           "position": {"x": x, "y": y}}
    steps.append(new)
    if around:
        line = around[0]
        # The line keeps its branch and its condition up to the new step.
        links.append({"from_step": new["id"], "to_step": line["to_step"],
                      **({"to_port": line["to_port"]} if line.get("to_port") else {})})
        line["to_step"] = new["id"]
        line.pop("to_port", None)
    else:
        links.append({"from_step": anchor["id"], "to_step": new["id"]})
    return None


def _remove(pipeline: dict, step: dict) -> str | None:
    links = pipeline["connections"]
    into = [c for c in links if c["to_step"] == step["id"]]
    out = [c for c in links if c["from_step"] == step["id"]]
    if len(into) > 1 or (into and len(out) > 1):
        return f'"{step.get("label")}" joins or splits the pipeline, so remove it on the canvas'
    kept = [c for c in links if step["id"] not in (c["from_step"], c["to_step"])]
    if into and out:
        kept.append({**into[0], "to_step": out[0]["to_step"], **({"to_port": out[0]["to_port"]} if out[0].get("to_port") else {})})
    pipeline["connections"] = kept
    pipeline["steps"] = [s for s in pipeline["steps"] if s["id"] != step["id"]]
    return None


def edit_with_rules(pipeline: dict[str, Any], text: str) -> Edit:
    """Apply every instruction that can be read; list the rest."""
    done = Edit(copy.deepcopy(pipeline))
    done.pipeline.setdefault("connections", [])
    work = done.pipeline
    for clause in clauses(tidy(text)):
        clause = without_politeness(clause)
        side, anchor = "", None
        lead = _LEADING_ANCHOR_RE.match(clause) or _ANCHOR_RE.search(clause)
        if lead:
            anchor = _find(work["steps"], lead.group("name"))
            # "where created is after 2024-01-01" is a condition, not a place.
            if anchor is not None:
                side = lead.group("side").lower()
                clause = (clause[:lead.start()] + clause[lead.end():]).strip()
        replacing = bool(_INSTEAD_RE.search(clause))
        clause = _INSTEAD_RE.sub("", clause)

        m = _CHANGE_FILTER_RE.match(clause)
        if m:
            target, condition = _find(work["steps"], "filter"), to_condition(m.group("rest"))
            if target is None or condition is None:
                done.unclear.append(clause)
                continue
            target["params"] = {**(target.get("params") or {}), "condition": condition}
            if str(target.get("label", "")).startswith("Filter: "):
                target["label"] = f"Filter: {condition[:40]}"
            done.changes.append(f'changed the filter to {condition}')
            continue

        op = read_clause(clause)
        m = _REMOVE_RE.match(clause)
        # "remove duplicates" adds a step; "remove the duplicates step" takes one out.
        if m and (m.group("kind") or not isinstance(op, dict)):
            target = _find(work["steps"], m.group("name"))
            if target is not None:
                why = _remove(work, target)
                (done.unclear if why else done.changes).append(f"{clause}: {why}" if why else f'removed "{target.get("label")}"')
                continue
        # "add a filter" is a step whose inputs the plan asks for. "remove the
        # discounts" names nothing here, so it is not turned into a filter.
        if isinstance(op, str) and not m and not re.match(r"^(?:removes?|deletes?|drops?)\b", clause, re.IGNORECASE):
            op = open_step(op)
        if isinstance(op, dict):
            same = [s for s in work["steps"] if s.get("type") == op["type"]]
            if replacing and len(same) == 1:
                same[0]["params"] = {**(same[0].get("params") or {}), **op["params"]}
                same[0]["label"] = op["label"]
                done.changes.append(f'changed "{op["label"]}"')
                continue
            why = _place(work, op, side, anchor)
            (done.unclear if why else done.changes).append(f"{clause}: {why}" if why else f'added "{op["label"]}"')
            continue
        path = read_output_file(clause)
        if path:
            sinks = [s for s in work["steps"] if _is_sink(s)]
            if len(sinks) == 1 and sinks[0].get("type") in _FILE_SINKS:
                sinks[0].update(type="file_sink", label=f"Write {path.rsplit('/', 1)[-1]}", params={"file_path": path})
                done.changes.append(f"now writes {path}")
                continue
            if not sinks:
                why = _place(work, {"type": "file_sink", "label": f"Write {path.rsplit('/', 1)[-1]}", "params": {"file_path": path}}, side, anchor)
                (done.unclear if why else done.changes).append(f"{clause}: {why}" if why else f"added a step that writes {path}")
                continue
        done.unclear.append(clause)
    return done


# ── With a model ──────────────────────────────────────────────────────────

def describe_for_model(pipeline: dict[str, Any], text: str) -> str:
    """The request with the open pipeline in it, without secrets or positions."""
    shown = {
        "name": pipeline.get("name") or "",
        "steps": [
            {"id": s.get("id"), "type": s.get("type"), "label": s.get("label"),
             "params": {k: v for k, v in (s.get("params") or {}).items() if not str(k).startswith("_") and v not in ("", None, [], {})}}
            for s in pipeline.get("steps") or []
        ],
        "connections": [
            {k: c[k] for k in ("from_step", "to_step", "from_port", "to_port", "condition") if c.get(k)}
            for c in pipeline.get("connections") or []
        ],
    }
    safe = sanitize_for_llm(shown).payload
    return (
        "This pipeline is open on the canvas:\n"
        f"{json.dumps(safe, default=str)}\n\n"
        f"Change it as asked: {text}\n\n"
        "Return the WHOLE pipeline after the change, in the usual JSON. Keep each existing step's \"id\", "
        "type and params exactly as they are unless the request changes them, give a new step no id, and name "
        "steps in \"connections\" by their array index. Say in \"explanation\" what you changed."
    )


def _put_back(old: Any, new: Any) -> Any:
    """A value the model saw masked, or did not see, goes back to what it was."""
    if isinstance(new, dict) and isinstance(old, dict):
        hidden = {k: v for k, v in old.items() if k not in new and DENY_FIELD_PATTERN.search(str(k))}
        return {**hidden, **{k: _put_back(old.get(k), v) for k, v in new.items()}}
    if isinstance(new, list) and isinstance(old, list) and len(new) == len(old):
        return [_put_back(o, n) for o, n in zip(old, new)]
    return old if isinstance(new, str) and _REDACTED in new and old is not None else new


def keep_step_ids(original: dict[str, Any], answer: dict[str, Any]) -> None:
    """Models drop or invent ids. A step with the same type and label is the
    same step, and has to keep its settings."""
    known = {str(s["id"]): s for s in original.get("steps") or []}
    steps = [s for s in answer.get("steps") or [] if isinstance(s, dict)]
    taken = {str(s.get("id")) for s in steps}
    for step in steps:
        if str(step.get("id")) in known:
            continue
        step.pop("id", None)
        same = [i for i, s in known.items() if i not in taken
                and (s.get("type"), s.get("label")) == (step.get("type"), step.get("label"))]
        if len(same) == 1:
            step["id"] = same[0]
            taken.add(same[0])
    for step in steps:
        old = known.get(str(step.get("id")))
        if old and step.get("type") == old.get("type") == "rename":
            # A Rename someone made does what it did. Only a new one keeps the other columns.
            params = step.get("params") or {}
            step["params"] = {"keep_unmapped": (old.get("params") or {}).get("keep_unmapped", False), **params}


def merge_model_edit(original: dict[str, Any], changed: dict[str, Any]) -> list[str]:
    """Restore on ``changed`` what the model did not see, and list the changes.

    Raises ValueError when a masked value could not be restored.
    """
    before = {str(s["id"]): s for s in original.get("steps") or []}
    changes: list[str] = []
    for step in changed.get("steps") or []:
        old = before.get(str(step.get("id")))
        if old is None:
            changes.append(f'added "{step.get("label")}"')
            continue
        step["position"] = dict(old.get("position") or step.get("position") or {})
        if step.get("type") != old.get("type"):
            changes.append(f'changed "{old.get("label")}" to "{step.get("label")}"')
            continue
        was = old.get("params") or {}
        params = {**was, **_put_back(was, step.get("params") or {})}
        if params.get("keep_unmapped") is False and "keep_unmapped" not in was:
            del params["keep_unmapped"]
        step["params"] = params
        if params != was:
            changes.append(f'changed "{step.get("label")}"')
    if _REDACTED in json.dumps(changed.get("steps") or [], default=str):
        raise ValueError("a masked value came back in a place it was not in before")
    after = {str(s.get("id")) for s in changed.get("steps") or []}
    changes += [f'removed "{s.get("label")}"' for i, s in before.items() if i not in after]
    if _keep_lines(original.get("connections") or [], changed) and not changes:
        changes.append("changed the lines between the steps")
    if any(str(s["id"]) not in before for s in changed.get("steps") or []):
        _spread(changed, before)
    return changes


def _keep_lines(old_lines: list[dict[str, Any]], changed: dict[str, Any]) -> bool:
    """Branches, conditions and table names stay on the lines that had them, and
    move to the new line when a step was put in between."""
    old = {(str(c["from_step"]), str(c["to_step"])): c for c in old_lines}
    lines = changed.get("connections") or []
    now = {(c["from_step"], c["to_step"]) for c in lines}
    gone = [c for pair, c in old.items() if pair not in now]
    for line in lines:
        same = old.get((line["from_step"], line["to_step"]))
        if same:
            line.update({**same, **{k: v for k, v in line.items() if v}})
            continue
        left = [c for c in gone if c["from_step"] == line["from_step"]]
        came = [c for c in gone if c["to_step"] == line["to_step"]]
        if len(left) == 1:
            for key in ("from_port", "condition"):
                if left[0].get(key):
                    line.setdefault(key, left[0][key])
        if len(came) == 1:
            for key in ("to_port", "alias"):
                if came[0].get(key):
                    line.setdefault(key, came[0][key])
    return now != set(old)


def _spread(pipeline: dict[str, Any], before: dict[str, Any]) -> None:
    """Give new steps a free place to the right of what feeds them."""
    at = {str(s["id"]): s for s in pipeline["steps"]}
    for step in pipeline["steps"]:
        if str(step["id"]) in before:
            continue
        feeds = [at[str(c["from_step"])] for c in pipeline.get("connections") or []
                 if str(c.get("to_step")) == str(step["id"]) and str(c.get("from_step")) in at]
        if not feeds:
            continue
        x = max(float(f["position"].get("x") or 0) for f in feeds) + 350
        y = float(feeds[0]["position"].get("y") or 100)
        for other in pipeline["steps"]:
            if other is not step and float((other.get("position") or {}).get("x") or 0) >= x:
                other["position"]["x"] = float(other["position"]["x"]) + 350
        step["position"] = {"x": x, "y": y}


__all__ = ["Edit", "describe_for_model", "edit_with_rules", "keep_step_ids", "merge_model_edit"]
