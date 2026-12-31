from __future__ import annotations

import sys
import types

import pytest

from revoluzen_flow.connections.mssql_odbc import (
    build_mssql_odbc_conn_str,
    certificate_advice,
    select_mssql_odbc_driver,
)
from revoluzen_flow.connections.tester import ConnectionTester


class FakePyodbc:
    def __init__(self, drivers: list[str]) -> None:
        self._drivers = drivers

    def drivers(self) -> list[str]:
        return self._drivers


def test_selects_newest_installed_sql_server_driver() -> None:
    pyodbc = FakePyodbc(["SQL Server", "ODBC Driver 17 for SQL Server"])

    assert select_mssql_odbc_driver(pyodbc) == "ODBC Driver 17 for SQL Server"


def test_respects_preferred_installed_driver() -> None:
    pyodbc = FakePyodbc(["ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server"])

    assert select_mssql_odbc_driver(pyodbc, "ODBC Driver 17 for SQL Server") == (
        "ODBC Driver 17 for SQL Server"
    )


def test_build_conn_str_defaults_driver_18_to_optional_encryption() -> None:
    pyodbc = FakePyodbc(["ODBC Driver 18 for SQL Server"])

    conn_str = build_mssql_odbc_conn_str(
        {
            "host": "sql.example.com",
            "port": 14330,
            "database": "warehouse",
            "user": "revoluzen_flow",
            "password": "secret",
        },
        pyodbc,
        timeout=7,
    )

    assert "DRIVER={ODBC Driver 18 for SQL Server};" in conn_str
    assert "SERVER=sql.example.com,14330;" in conn_str
    assert "DATABASE=warehouse;" in conn_str
    assert "UID=revoluzen_flow;PWD=secret;" in conn_str
    assert "Encrypt=optional;" in conn_str
    assert "TrustServerCertificate=no;" in conn_str
    assert "Connection Timeout=7;" in conn_str


def test_build_conn_str_supports_windows_auth_and_explicit_encrypt() -> None:
    pyodbc = FakePyodbc(["ODBC Driver 17 for SQL Server"])

    conn_str = build_mssql_odbc_conn_str(
        {
            "host": "localhost",
            "database": "master",
            "windows_auth": True,
            "encrypt": "strict",
            "trust_server_certificate": False,
        },
        pyodbc,
    )

    assert "Trusted_Connection=yes;" in conn_str
    assert "Encrypt=strict;" in conn_str
    assert "TrustServerCertificate=no;" in conn_str


@pytest.mark.parametrize("driver", ["ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server"])
@pytest.mark.parametrize("saved, wanted", [(None, "no"), (False, "no"), ("false", "no"), (True, "yes"), ("yes", "yes")])
def test_the_certificate_is_accepted_unchecked_only_when_the_connection_says_so(driver, saved, wanted) -> None:
    """With driver 18 it always was, until 2026-12-31."""
    config = {"host": "h", "database": "d", "user": "u", "password": "p", "encrypt": True}
    if saved is not None:
        config["trust_server_certificate"] = saved
    text = build_mssql_odbc_conn_str(config, FakePyodbc([driver]))
    assert f"Encrypt=yes;TrustServerCertificate={wanted};" in text


@pytest.fixture
def opened(monkeypatch):
    """Every connection string given to the driver; none of them connects."""
    texts: list[str] = []

    class Refused(Exception):
        pass

    def connect(text, *a, **k):
        texts.append(text)
        raise Refused

    fake = types.SimpleNamespace(drivers=lambda: ["ODBC Driver 18 for SQL Server"], connect=connect, Error=Refused)
    monkeypatch.setitem(sys.modules, "pyodbc", fake)
    return texts


CONFIG = {"host": "h", "port": 1433, "database": "d", "user": "u", "username": "u", "password": "p"}


def _every_way_to_connect(config):
    from revoluzen_flow.connectors import jdbc_dialects
    from revoluzen_flow.engine.bulk_load.dialects.mssql import MSSQLBulkLoader
    from revoluzen_flow.nodes.activities import DbSinkNode
    from revoluzen_flow.nodes.sinks import WarehouseSinkNode

    return {
        "test": lambda: ConnectionTester()._test_mssql(config),
        "source": lambda: jdbc_dialects._mssql_reader(config, "SELECT 1", "", 1),
        "destination": lambda: DbSinkNode({})._write_mssql(config, "t", ["a"], [(1,)], "append"),
        "warehouse": lambda: WarehouseSinkNode._connect("mssql", config),
        "merge": lambda: MSSQLBulkLoader()._connect(config),
    }


@pytest.mark.parametrize("trust, wanted", [(False, "no"), (True, "yes")])
@pytest.mark.parametrize("way", ["test", "source", "destination", "warehouse", "merge"])
def test_every_way_to_connect_uses_the_settings(opened, way, trust, wanted) -> None:
    config = {**CONFIG, "encrypt": True, "trust_server_certificate": trust}
    try:
        _every_way_to_connect(config)[way]()
    except Exception:  # noqa: BLE001 - the driver refuses on purpose
        pass
    assert len(opened) == 1
    assert "Encrypt=yes" in opened[0] and f"TrustServerCertificate={wanted}" in opened[0]


def test_a_refused_certificate_says_what_to_do() -> None:
    error = ("[08001] [Microsoft][ODBC Driver 18 for SQL Server]SSL Provider: The certificate chain was issued by "
             "an authority that is not trusted.")
    assert "Trust Server Certificate" in certificate_advice(error)
    assert certificate_advice("Login failed for user 'sa'.") == ""
