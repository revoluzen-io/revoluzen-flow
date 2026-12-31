"""The Test button checks a server's certificate unless Verify SSL is off.

A local HTTPS server with a certificate of its own stands in for a server that
must not be trusted. What reaches it is recorded, so the tests also show that
an API key is not sent to it.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import ssl
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

pytest.importorskip("cryptography")

from revoluzen_flow.api.credentials import _test_credential_connectivity
from revoluzen_flow.connections.store import ConnectionStore
from revoluzen_flow.connections.tester import ConnectionTester


def _certificate(folder):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return cert_file, key_file


@pytest.fixture()
def server(tmp_path):
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            seen.append(self.headers.get("Authorization"))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = json.dumps({"data": {"__schema": {"queryType": {"name": "Query"}, "types": [{"name": "A"}]}}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    cert_file, key_file = _certificate(tmp_path)
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"https://127.0.0.1:{httpd.server_port}/graphql", seen=seen, cert_file=cert_file)
    httpd.shutdown()
    httpd.server_close()


def _graphql(config):
    result = ConnectionTester()._test_graphql({"endpoint": config.pop("url"), "api_key": "test-key", **config})
    return result["success"], result.get("error") or ""


def _saved_connection(config):
    connection = SimpleNamespace(name="c", type="rest_api", config=config, credential_id=None)
    store = SimpleNamespace(get=lambda _id: connection, _test_http=ConnectionStore._test_http)
    result = ConnectionStore.test_connection(store, "c1")
    return result["status"] == "ok", result["message"]


def _credential(config):
    result = _test_credential_connectivity(SimpleNamespace(name="c", type="rest_api", config=config))
    return result["status"] == "ok", result["message"]


CHECKS = pytest.mark.parametrize("check", [_graphql, _saved_connection, _credential])


@CHECKS
@pytest.mark.parametrize("setting", [{}, {"ssl_verify": True}, {"ssl_verify": "true"}])
def test_an_untrusted_certificate_is_refused_and_nothing_is_sent(server, check, setting):
    ok, message = check({"url": server.url, **setting})
    assert not ok
    assert "certificate" in message.lower()
    assert server.seen == []


@CHECKS
@pytest.mark.parametrize("off", [False, "false"])
def test_verify_ssl_off_accepts_it(server, check, off):
    ok, message = check({"url": server.url, "ssl_verify": off})
    assert ok, message
    assert len(server.seen) == 1


@CHECKS
def test_a_trusted_certificate_passes(server, check, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(server.cert_file))
    # urlopen keeps one shared opener, and from Python 3.12 that opener keeps the
    # certificates it first loaded. Start with a new one so this server's is read.
    monkeypatch.setattr(urllib.request, "_opener", None)
    ok, message = check({"url": server.url})
    assert ok, message
    assert len(server.seen) == 1
