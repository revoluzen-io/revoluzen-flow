"""Two DuckDBs that both need the disk for spare memory do not touch each other.

They shared one folder, and DuckDB before 2.0 names its files alike in every
instance: the server process crashed, or a total was wrong (2026-12-29, DuckDB
1.5.4; 2.0.0 did neither). The large runs are
in a process of their own here, because the old fault ended the process. Each
is compared with the same work done alone: rows, total and checksum."""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from revoluzen_flow import runtime_config
from revoluzen_flow.engine import executor, spill_folder
from revoluzen_flow.security import sql_sandbox

APP = Path(executor.__file__).parents[1]

# argv: the spill folder, "own" or "shared" (as it was before), this server's number
_START = """
import os, sys, threading, time
from revoluzen_flow import runtime_config
from revoluzen_flow.engine import executor, spill_folder
base, mode, me = sys.argv[1], sys.argv[2], int(sys.argv[3])
runtime_config.DUCKDB_TEMP_DIRECTORY = base
runtime_config.DUCKDB_THREADS = 2
runtime_config.DUCKDB_MEMORY_LIMIT = "100MB"
os.makedirs(base, exist_ok=True)
if mode == "shared":
    spill_folder.new = lambda b=None: base.replace(os.sep, "/")
seen = set()
"""

_RUNS = _START + """
CHECK = "SELECT count(*), sum(v)::VARCHAR, bit_xor(hash(i, v, s))::VARCHAR FROM t"
def work(opener, k):
    conn = opener._open_duckdb()
    try:
        conn.execute(f"CREATE TABLE t AS SELECT i, (i * 7 + {k}) % 1000003 AS v, 'run {k} row ' || i || repeat('x', 80) AS s FROM range(1000000) x(i)")
        got = conn.execute(CHECK).fetchone()
        assert conn.execute("SELECT count(*) FROM duckdb_temporary_files()").fetchone()[0], "it did not use the disk"
        return got
    finally:
        conn.close()
keys = [me * 10 + k for k in range(3)]
alone = {k: work(executor, k) for k in keys}
wrong = []
def run(k):
    for opener in (executor, executor):
        try:
            got = work(opener, k)
            if got != alone[k]:
                wrong.append((k, got, alone[k]))
        except Exception as exc:
            wrong.append((k, repr(exc)[:200]))
threads = [threading.Thread(target=run, args=(k,)) for k in keys]
[t.start() for t in threads]; [t.join() for t in threads]
print("wrong:", wrong)
"""

_LOOP = _START + """
from revoluzen_flow.engine import checkpoint_store
from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.ir.versioning import WorkflowStore
from revoluzen_flow.monitoring.store import ExecutionStore
from revoluzen_flow.storage.database import Database
data = os.path.join(base, "..", "data"); os.makedirs(data, exist_ok=True)
db = Database(os.path.join(data, "flow.db")); checkpoint_store.checkpoint_store._db = db
store = WorkflowStore(db=db); state = {"store": store, "execution_store": ExecutionStore(db=db)}
open(os.path.join(data, "stores.csv"), "w").write("store\\n" + "".join(f"{i}\\n" for i in range(1, 5)))
def wf(wid, steps, **extra):
    return Workflow.model_validate({"id": wid, "name": wid, "steps": steps, **extra, "connections": [
        {"from_step": a["id"], "to_step": b["id"]} for a, b in zip(steps, steps[1:])]})
stores = {"id": "src", "type": "csv_source", "params": {"file_path": os.path.join(data, "stores.csv")}}
big = ("SELECT count(*) AS n, sum(v)::VARCHAR AS total, bit_xor(hash(s, v))::VARCHAR AS checksum FROM (SELECT s, sum(v) AS v FROM "
       "(SELECT 'item ${param.store} row ' || i || repeat('x', 60) AS s, (i * 7 + ${param.store}) % 1000003 AS v FROM range(700000) x(i)) GROUP BY s)")
store.save(wf("child", [stores, {"id": "big", "type": "execute_sql_task", "params": {"sql": big, "return_mode": "full"}},
                        {"id": "write", "type": "csv_sink", "params": {"file_path": "out_${param.store}.csv"}}],
              parameters=[{"name": "store", "type": "int", "default": 0}]), change_summary="t", created_by="t")
def items(how):
    out = WorkflowExecutor(data_dir=data, app_state=state).execute_workflow(
        wf("parent", [stores, {"id": "each", "type": "foreach_pipeline", "params": {"pipeline_id": "child", **how}}]),
        full_run=True, run_id=os.urandom(6).hex())
    assert out.status == "success", {k: r.error for k, r in out.step_results.items()}
    return {i: open(os.path.join(data, f"out_{i}.csv")).read() for i in range(1, 5)}
def watch():
    while not done.is_set():
        now = [n for n in os.listdir(base) if not n.endswith(".lock")]
        most[0] = max(most[0], len(now)); time.sleep(0.01)
done, most, wrong = threading.Event(), [0], []
alone = items({})
w = threading.Thread(target=watch); w.start()
for _ in range(2):
    got = items({"max_parallel": 4})
    if got != alone: wrong.append((got, alone))
done.set(); w.join()
print("wrong:", wrong); print("at once:", most[0]); print("different items:", len(set(got.values())))
"""


def _start(script: str, base: Path, mode: str = "own", me: int = 0) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "REVOLUZEN_FLOW_DATA_DIR": str(base.parent / "app")}
    return subprocess.Popen([sys.executable, "-c", script, str(base), mode, str(me)], env=env, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _answer(process: subprocess.Popen) -> str:
    out, err = process.communicate(timeout=180)
    assert process.returncode == 0, f"the process ended with {process.returncode}: {err[-900:]}"
    assert "wrong: []" in out, out[-1500:]
    return out


def test_large_runs_at_the_same_time_keep_their_own_rows(tmp_path):
    base = tmp_path / "it's spill"
    _answer(_start(_RUNS, base))
    assert os.listdir(base) == []  # no folder, and no lock file, stays behind


def test_two_servers_that_share_the_folder_keep_their_own_rows(tmp_path):
    base = tmp_path / "spill"
    servers = [_start(_RUNS, base, me=n) for n in (1, 2)]
    for server in servers:
        _answer(server)
    assert os.listdir(base) == []


def test_parallel_items_of_a_for_each_keep_their_own_rows(tmp_path):
    base = tmp_path / "spill"
    out = _answer(_start(_LOOP, base))
    assert int(re.search(r"at once: (\d+)", out)[1]) >= 2, "the items did not use the disk at the same time"
    assert "different items: 4" in out
    assert os.listdir(base) == []


@pytest.fixture
def base(tmp_path, monkeypatch):
    folder = tmp_path / "spill"
    monkeypatch.setattr(runtime_config, "DUCKDB_TEMP_DIRECTORY", str(folder))
    monkeypatch.setattr(runtime_config, "DUCKDB_THREADS", 2)
    monkeypatch.setattr(runtime_config, "DUCKDB_MEMORY_LIMIT", "100MB")
    return folder


def _folders(base) -> list[str]:
    return [n for n in os.listdir(base) if not n.endswith(".lock")] if base.exists() else []


SPILLS = ("SELECT count(*) AS n FROM (SELECT s, count(*) FROM (SELECT i || repeat('x', 80) AS s FROM "
          "range({rows}) x(i)) GROUP BY s)")


def _pipeline(sql, **extra):
    from revoluzen_flow.ir.schema import Workflow
    return Workflow.model_validate({"id": "p", "name": "p", "connections": [], **extra,
                                    "steps": [{"id": "s", "type": "execute_sql_task", "params": {"sql": sql}}]})


@pytest.mark.parametrize("ends", ["success", "failure", "stop", "time limit"])
def test_no_folder_is_left_however_the_run_ends(base, tmp_path, ends):
    from revoluzen_flow.engine.cancellation import cancel_run
    from revoluzen_flow.engine.executor import WorkflowExecutor
    sql = SPILLS.format(rows=1_200_000)
    if ends in ("stop", "time limit"):  # goes on for minutes with its rows on the disk
        sql = sql.replace("GROUP BY s)", "GROUP BY s) a, range(1000000) b WHERE length(a.s) <> b.range")
    if ends == "failure":
        sql = sql.replace("count(*) AS n", "error('no ' || count(*)) AS n")
    settings = {"metadata": {"execution_settings": {"max_runtime_minutes": 0.05}}} if ends == "time limit" else {}
    box, seen = {}, set()
    run = threading.Thread(target=lambda: box.update(result=WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(
        _pipeline(sql, **settings), run_id=f"spill-{ends}", full_run=True)))
    run.start()
    until = time.monotonic() + 60
    while run.is_alive() and time.monotonic() < until:
        now = _folders(base)
        if now and ends == "stop" and not seen:
            cancel_run(f"spill-{ends}", "Stopped by a test")
        seen.update(now)
        time.sleep(0.005)
    assert not run.is_alive()
    result = box["result"]
    said = f"{result.stop_message} {result.step_results['s'].error}"
    assert (result.status, True) == {
        "success": ("success", True), "failure": ("error", "no 1200000" in said),
        "stop": ("cancelled", "Stopped by a test" in said), "time limit": (result.status, "limit" in said),
    }[ends], said
    assert seen, "the run did not use the disk"
    assert _folders(base) == []


@pytest.mark.parametrize("opener", [executor._open_duckdb, spill_folder.connect])
def test_every_connection_has_a_folder_of_its_own_in_the_servers_folder(opener, base):
    conns = [opener() for _ in range(3)]
    folders = {c.execute("SELECT current_setting('temp_directory')").fetchone()[0] for c in conns}
    assert len(folders) == 3 and {os.path.dirname(f) for f in folders} == {base.as_posix()}
    assert _folders(base) == []  # made only when it is needed


def test_the_application_opens_no_duckdb_with_the_shared_default_folder():
    """A new ``duckdb.connect()`` would share ``.tmp`` with every other one."""
    allowed = {
        "engine/spill_folder.py", "engine/executor.py",  # set it themselves
        "connections/catalog.py",  # a database file of the user: DuckDB uses "<file>.tmp"
    }
    found = set()
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "duckdb" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect" \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "duckdb":
                found.add(path.relative_to(APP).as_posix())
    assert found <= allowed, f"open these with spill_folder.connect(): {sorted(found - allowed)}"


def test_the_sandbox_lets_a_run_spill_but_not_read_the_folder_of_another(base, tmp_path):
    from types import SimpleNamespace
    other = base / "run-another"
    other.mkdir(parents=True)
    (other / "rows.txt").write_text("rows of another run")
    names_it = SimpleNamespace(steps=[SimpleNamespace(type="csv_source", params={"file_path": str(other / "rows.txt"), "folder": str(base)})])
    dirs, files, _ = sql_sandbox.allowlist(names_it, str(tmp_path))
    assert not [p for p in dirs + files if "spill" in p.replace(tmp_path.as_posix(), "")]

    conn = spill_folder.connect()
    conn.execute("SET memory_limit='100MB'")
    conn.execute("SET allowed_directories=['" + (tmp_path / "data").as_posix() + "/']")
    conn.execute("SET enable_external_access=false")
    conn.execute("SET lock_configuration=true")
    assert conn.execute(SPILLS.format(rows=1_200_000)).fetchone() == (1_200_000,)
    with pytest.raises(Exception, match="Permission Error"):
        conn.execute(f"SELECT * FROM read_text('{(other / 'rows.txt').as_posix()}')").fetchall()
    with pytest.raises(Exception, match="Permission Error"):
        conn.execute(f"SELECT * FROM glob('{base.as_posix()}/*/*')").fetchall()
    conn.close()


_HOLDS = textwrap.dedent("""
    import os, sys
    from revoluzen_flow.engine import spill_folder
    path = spill_folder.new(sys.argv[1]); os.makedirs(path); open(os.path.join(path, "file.tmp"), "w").write("x")
    print(path, flush=True); sys.stdin.read()
""")


def test_folders_of_a_killed_server_go_and_those_in_use_stay(tmp_path):
    server = lambda: subprocess.Popen(  # noqa: E731
        [sys.executable, "-c", _HOLDS, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    killed, alive = server(), server()
    try:
        gone, used = killed.stdout.readline().strip(), alive.stdout.readline().strip()
        killed.kill()
        killed.wait(10)
        stay = ["run-other-machine-aaaaaaaaaaaa-000000000000", f"run-{spill_folder._HOST}-bbbbbbbbbbbb-000000000000", "somebody-else"]
        for name in stay:
            (tmp_path / name).mkdir()
        (tmp_path / "run-other-machine-aaaaaaaaaaaa.lock").write_text("")

        mine = spill_folder.new(str(tmp_path))  # the first use tidies up

        assert not os.path.exists(gone) and not os.path.exists(re.sub(r"-[0-9a-f]{12}$", ".lock", gone))
        assert os.path.exists(os.path.join(used, "file.tmp"))
        assert all((tmp_path / name).is_dir() for name in stay)
        assert os.path.exists(re.sub(r"-[0-9a-f]{12}$", ".lock", mine))
    finally:
        for process in (killed, alive):
            process.kill()
            process.wait(10)
            process.stdin.close(), process.stdout.close()
