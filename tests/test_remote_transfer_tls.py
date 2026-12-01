"""Generated certificates and loopback HTTPS establish software transport behavior only."""

import http.client
import json
import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from test_remote_transfer import values

from khipu.remote_transfer import MutualTLS, transfer


def test_actual_mutual_tls_transfer_refuses_unauthenticated_client(tmp_path):
    executable = shutil.which("openssl")
    if not executable:
        pytest.skip("OpenSSL CLI unavailable for generated certificate fixture")
    ca, ca_key = tmp_path / "ca.crt", tmp_path / "ca.key"
    ca_config = tmp_path / "ca.conf"
    ca_config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=ca\nprompt=no\n[dn]\nCN=fixture-ca\n[ca]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
    )

    def run(*args):
        subprocess.run(
            [executable, *map(str, args)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )

    run(
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-days",
        "1",
        "-config",
        ca_config,
        "-keyout",
        ca_key,
        "-out",
        ca,
    )
    for name in ("server", "client"):
        run(
            "req",
            "-new",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=fixture-" + name,
            "-keyout",
            tmp_path / (name + ".key"),
            "-out",
            tmp_path / (name + ".csr"),
        )
        extension = tmp_path / (name + ".ext")
        extension.write_text(
            "basicConstraints=critical,CA:FALSE\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\nkeyUsage=critical,digitalSignature,keyEncipherment\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage="
            + ("serverAuth" if name == "server" else "clientAuth")
        )
        run(
            "x509",
            "-req",
            "-days",
            "1",
            "-in",
            tmp_path / (name + ".csr"),
            "-CA",
            ca,
            "-CAkey",
            ca_key,
            "-CAcreateserial",
            "-extfile",
            extension,
            "-out",
            tmp_path / (name + ".crt"),
        )
    peer, snapshot, data = values()
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append(self.connection.getpeercert()["subject"])
            body = json.dumps(snapshot).encode() if self.path.endswith("snapshot") else data
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(tmp_path / "server.crt", tmp_path / "server.key")
    context.load_verify_locations(cafile=ca)
    context.verify_mode = ssl.CERT_REQUIRED
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    peer = peer.model_copy(update={"origin": f"https://127.0.0.1:{port}"})
    transport = MutualTLS(
        peer, ca=ca, certificate=tmp_path / "client.crt", key=tmp_path / "client.key"
    )
    try:
        receipt = transfer(peer, transport, tmp_path / "copies", threading.Event(), now=1000)
        assert receipt["state"] == "complete" and len(observed) == 2
        assert "fixture-client" in str(observed)
        untrusted = http.client.HTTPSConnection(
            "127.0.0.1", port, context=ssl.create_default_context(cafile=str(ca)), timeout=2
        )
        try:
            with pytest.raises((ssl.SSLError, OSError, http.client.HTTPException)):
                untrusted.request("GET", "/bridge/v1/snapshot")
                untrusted.getresponse()
        finally:
            untrusted.close()
        assert len(observed) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert not thread.is_alive()
