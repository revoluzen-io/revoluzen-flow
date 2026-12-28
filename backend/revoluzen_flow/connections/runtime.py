"""Runtime helpers for local-network / air-gapped deployments.

Three concerns this module exists to solve:

  1. Per-connection TLS verification toggle — internal services with
     self-signed certs can't be browsed/extracted unless the operator
     opts in to disabling verification for that specific connection.

  2. Air-gapped mode — when `REVOLUZEN_FLOW_AIR_GAPPED=1`, every outbound
     call the product makes on its own initiative (telemetry, update
     check, OpenRouter price/model feed, Ollama model pulls, HuggingFace
     and DuckDB extension downloads, driver installs from PyPI, …)
     short-circuits through `air_gap_blocks()` with one log line. Calls
     to what the user configured (connections, AI providers) still go
     out. The UI surfaces a badge so operators know they're running
     offline-safe.

  3. Reachability preflight — a small synchronous probe the engine
     can call before kicking off a long-running run, so unreachable
     sources fail in seconds instead of consuming 5+ minutes of AIMD
     failure budget.

Each helper is intentionally tiny so callers can use it without
pulling in extra deps.
"""

from __future__ import annotations

import logging
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


# ── TLS verification ────────────────────────────────────────────────

def _bool_env(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return default


def resolve_verify_ssl(config: dict | None) -> bool:
    """Return whether to verify TLS for this connection.

    Precedence:
      1. Per-connection `config["verify_ssl"]` if explicitly set
      2. `REVOLUZEN_FLOW_VERIFY_SSL` env var (defaults true)
      3. Default true

    Use the per-connection override only for self-signed internal
    services. Disabling globally via env is a development-only escape
    hatch — production deployments should fix the trust store instead.
    """
    if config is not None and "verify_ssl" in config:
        return bool(config["verify_ssl"])
    return _bool_env("REVOLUZEN_FLOW_VERIFY_SSL", default=True)


# ── Air-gapped mode ─────────────────────────────────────────────────

def is_air_gapped() -> bool:
    """True when `REVOLUZEN_FLOW_AIR_GAPPED=1` (or true/yes/on) is set.

    When true, callers MUST short-circuit any outbound HTTP they're
    about to make to a non-source host (telemetry, license check,
    public price feeds, etc.). Source-data calls — what the user
    actually configured connections for — still go out; that's the
    whole point of the deployment.
    """
    return _bool_env("REVOLUZEN_FLOW_AIR_GAPPED", default=False)


#: The status string API responses carry when a call was skipped because
#: of air-gapped mode. Stable: the UI and the docs both refer to it.
AIR_GAPPED_STATUS = "disabled: air-gapped"

_air_gap_logged: set[str] = set()


class AirGappedError(RuntimeError):
    """An outbound call was refused because air-gapped mode is on."""

    def __init__(self, what: str) -> None:
        super().__init__(
            f"{what} is {AIR_GAPPED_STATUS} (REVOLUZEN_FLOW_AIR_GAPPED is set). "
            "See docs/install/security-hardening.md for the offline-install steps."
        )
        self.what = what


def air_gap_blocks(what: str) -> bool:
    """True when air-gapped mode suppresses the outbound call ``what``.

    Call it right before the network call and skip the call when it
    returns True. Logs one INFO line per kind of call (then DEBUG) so the
    operator can see what was suppressed without the log filling up with
    every skipped telemetry event.

    The full list of call sites is in docs/install/security-hardening.md;
    keep the two in step.
    """
    if not is_air_gapped():
        return False
    if what in _air_gap_logged:
        logger.debug("air-gapped: skipped %s", what)
    else:
        _air_gap_logged.add(what)
        logger.info("air-gapped: skipped %s (REVOLUZEN_FLOW_AIR_GAPPED is set)", what)
    return True


def sentence_transformer_kwargs(model: str) -> dict:
    """Extra kwargs for ``SentenceTransformer(model, **kwargs)``.

    Air-gapped: load only from the local HuggingFace cache (or a local
    path), never from the Hub. A model that was not pre-downloaded then
    fails fast with a "not found locally" error instead of hanging on a
    download.
    """
    if not air_gap_blocks(f"HuggingFace Hub download of {model!r}"):
        return {}
    # Belt and braces for code paths inside transformers / huggingface_hub
    # that ignore local_files_only. setdefault so an operator's own value wins.
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    return {"local_files_only": True}


def ensure_duckdb_extension(conn, ext: str) -> None:
    """LOAD a DuckDB extension, INSTALLing it first only when allowed.

    ``INSTALL`` downloads from extensions.duckdb.org. Air-gapped, only a
    pre-installed extension (the Docker image ships them) can be loaded;
    anything else raises :class:`AirGappedError`.
    """
    try:
        conn.execute(f"LOAD {ext}")
        return
    except Exception:  # noqa: BLE001 — not installed; maybe install below
        pass
    if air_gap_blocks(f"DuckDB extension download ({ext})"):
        raise AirGappedError(f"Downloading the DuckDB '{ext}' extension")
    conn.execute(f"INSTALL {ext}")
    conn.execute(f"LOAD {ext}")


def disable_duckdb_autoinstall(conn) -> None:
    """Air-gapped: stop DuckDB auto-downloading extensions on first use.

    DuckDB fetches known extensions (httpfs, json, …) on demand by
    default. Already-installed ones still autoload.
    """
    if not is_air_gapped():
        return
    try:
        conn.execute("SET autoinstall_known_extensions=false")
    except Exception as exc:  # noqa: BLE001 — DuckDB version drift
        logger.warning("air-gapped: could not turn off DuckDB extension autoinstall (%s)", exc)


# ── Reachability preflight ──────────────────────────────────────────

@dataclass
class ReachabilityResult:
    reachable: bool
    target: str
    detail: str
    latency_ms: float | None


def check_reachability(url: str, *, timeout_s: float = 5.0) -> ReachabilityResult:
    """Quick TCP-level probe of the host:port a URL points to.

    Doesn't speak HTTP — just opens a socket. That's enough to detect
    'connection refused', 'host not found', 'firewall dropping
    packets', and 'wrong port' before we burn into a long-running
    extraction job. Returns within `timeout_s` either way.
    """
    import time
    parsed = urlparse(url if "://" in url else "http://" + url)
    host = parsed.hostname
    if not host:
        return ReachabilityResult(False, url, "no host in url", None)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    target = f"{host}:{port}"
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            latency = round((time.monotonic() - start) * 1000, 1)
            return ReachabilityResult(True, target, "tcp connect ok", latency)
    except socket.gaierror as exc:
        return ReachabilityResult(False, target, f"dns: {exc}", None)
    except (TimeoutError, socket.timeout):
        return ReachabilityResult(False, target,
                                     f"timeout after {timeout_s}s", None)
    except OSError as exc:
        return ReachabilityResult(False, target, f"{type(exc).__name__}: {exc}", None)


# ── Combined runtime status (for /api/system/runtime) ──────────────

def runtime_status() -> dict:
    return {
        "air_gapped": is_air_gapped(),
        "verify_ssl_default": _bool_env("REVOLUZEN_FLOW_VERIFY_SSL", default=True),
    }
