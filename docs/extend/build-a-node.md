# Build your own step

You can add a new step to the canvas with a small Python class. You need a
[source install](../install/readme.md#install-from-source), because the new step
becomes part of your copy of Flow.

## Check first if you need one

| You want to | Use |
|---|---|
| Change or calculate data | **SQL Transform**. It runs any DuckDB SQL, including joins, window functions and JSON. |
| Read from or write to a system Flow does not know | [Your own connector](build-a-connector.md) |
| Call an internal service for each row | **HTTP Request** |
| Do something none of these can | Your own step, as described here |

Flow has no step that runs Python you type into a pipeline.

## The example

This step marks orders above a limit. It takes four small changes.

### 1. Add the step type

In `backend/revoluzen_flow/ir/schema.py`, add one line to `StepType`:

```python
RISK_SCORE = "risk_score"
```

Flow refuses a pipeline with a step type that is not in this list.

### 2. Write the step

Create `backend/revoluzen_flow/nodes/risk_score.py`:

```python
from revoluzen_flow.ir.schema import StepType
from revoluzen_flow.nodes.base import BaseNode, ExecutionContext
from revoluzen_flow.nodes.registry import register


@register(StepType.RISK_SCORE)
class RiskScore(BaseNode):
    display_name = "Risk Score"
    category = "transform"
    description = "Mark orders above a limit"

    def execute(self, ctx: ExecutionContext):
        inputs = self.params.get("_input_step_ids", [])
        if not inputs:
            raise ValueError("Risk Score needs an input step")
        orders = ctx.get_input(inputs[0])
        limit = float(self.params.get("limit", 1000))
        return orders.project(f"*, amount > {limit} AS is_risky")

    @staticmethod
    def default_params():
        return {"limit": 1000}

    @staticmethod
    def param_schema():
        return [
            {"name": "limit", "type": "number", "label": "Limit", "default": 1000},
        ]
```

- `execute` gets the data from the step before it and returns a DuckDB relation.
- `param_schema` describes the settings form that opens on the canvas.
- Turn each setting into a number or check it before you put it in SQL, as
  `float()` does here. Never paste free text from a setting into a query.

### 3. Load it

In `backend/revoluzen_flow/nodes/registry.py`, add `risk_score` to the list of
imports in `get_registry()`.

### 4. Test it

Create `backend/tests/test_risk_score.py`:

```python
import duckdb

from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.risk_score import RiskScore


def test_marks_only_orders_above_the_limit():
    conn = duckdb.connect()
    ctx = ExecutionContext(conn)
    orders = conn.sql("SELECT * FROM (VALUES (1, 500), (2, 5000)) t(id, amount)")
    ctx.set_result("orders", orders)

    step = RiskScore({"limit": 1000, "_input_step_ids": ["orders"]})

    assert step.execute(ctx).fetchall() == [(1, 500, False), (2, 5000, True)]
```

Run it from the `backend` folder:

```bash
python -m pytest tests/test_risk_score.py
```

Restart Flow. The step is in the step panel on the left of the canvas. If you do
not see it, choose the **All** level.

## If your step changes something outside Flow

A step that sends a message or writes to another system must not do that in a
preview. Check it at the start of `execute`:

```python
if self.is_preview(ctx):
    return ctx.get_input(self.params["_input_step_ids"][0])
```

## Plugins

A plugin adds a step without a change to Flow's own code. Flow loads plugins from the
`plugins` folder in its data folder when it starts. A plugin runs with the same rights
as Flow, so install only code that you trust.

```text
plugins/
  risk/
    manifest.json
    nodes/
      risk_score.py
```

`manifest.json` names the class and its step type:

```json
{
  "id": "risk",
  "name": "Risk steps",
  "version": "1.0.0",
  "nodes": [
    {"module": "nodes.risk_score", "class": "RiskScore", "step_type": "risk_score"}
  ]
}
```

The class is the same as in the example above, without the `@register` line. For the
step type, use small letters, digits and underscores, starting with a letter. Two more
things tell Flow how to treat the step:

- `category = "source"` is a step that needs no input.
- `category = "output"`, or `writes_outside = True`, is a step that writes or sends.
  Flow leaves it out of a Sample run.

Restart Flow. If a step did not load, `GET /api/plugins` shows why.

Keep the plugin installed while a pipeline uses it. Without it, Flow cannot open that
pipeline.

If the step type is one that Flow already has, your class takes its place in every
pipeline.

## Share it

If your step is useful to others,
[tell us about it](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).
We cannot accept code from outside yet. [CONTRIBUTING.md](../../CONTRIBUTING.md)
explains why.

## Read next

- [Steps](../nodes.md): the steps Flow already has
- [Step settings](../NODE_REFERENCE.md): every setting of every step
- [Developer guide](../dev-guide.md): how the code is organised
