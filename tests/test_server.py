import akousma
import pytest
from akousmata_app import publication
from fastapi.testclient import TestClient

from khipu.server import create_app


def test_store_is_opt_in_and_unavailable_is_not_zero():
    with TestClient(create_app()) as client:
        assert client.get("/api/public/status").status_code == 503
        assert client.get("/api/status").json()["public_store"] is False


def test_missing_explicit_store_is_rejected(monkeypatch):
    monkeypatch.delenv("AKOUSMATA_PATH", raising=False)
    with pytest.raises(ValueError):
        create_app(with_store=True)


def test_only_current_public_grants_are_composed(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path))
    store = akousma.AkousmataStore(tmp_path)
    record = akousma.new_akousma(
        audio={"asset_id": "fixture", "uri": "file:///private/fixture.wav"},
        originating_app="fixture",
        summary="Approved fixture",
        extensions={"secret": {"innocent_name": "PRIVATE_CANARY"}},
    )
    record["provenance"]["consent_status"] = "owned"
    store.put(record)
    with TestClient(create_app(with_store=True)) as client:
        assert client.get("/api/public/status").json()["total"] == 0
        publication.grant(store, record["akousma_id"], ["summary"])
        assert client.get("/api/public/status").json()["total"] == 1
        page = client.get("/api/public/records").json()
        assert page["records"] == [publication.public_record(store, record["akousma_id"])]
        assert "PRIVATE_CANARY" not in str(page) and "/private/" not in str(page)
        for path in [
            "/api/health",
            "/api/settings",
            "/api/records",
            "/api/exports",
            "/api/audio/" + record["akousma_id"],
        ]:
            assert client.get(path).status_code == 404
        assert (
            client.post(
                "/api/records/" + record["akousma_id"] + "/publication",
                json={"fields": []},
            ).status_code
            == 404
        )
        publication.revoke(store, record["akousma_id"])
        assert client.get("/api/public/status").json()["total"] == 0
        assert client.get("/api/public/records/" + record["akousma_id"]).status_code == 404
        assert client.get("/api/public/status").headers["cache-control"] == "no-store"
    assert store.get(record["akousma_id"]) == record
    store.close()


def test_dashboard_is_loopback_only_and_public_only_mode_omits_it(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    with TestClient(create_app(tmp_path), client=("127.0.0.1", 1234)) as client:
        assert client.get("/dashboard").status_code == 200
        # Khipu opens at Now; the Listen group and Connections are owner pages like Stack.
        assert client.get("/", follow_redirects=False).headers["location"] == "/now"
        for page in ("/now", "/sessions", "/line", "/connections"):
            assert client.get(page).status_code == 200, page
        assert client.get("/cached-example").status_code == 200
        assert client.get("/participate").status_code == 404
        assert client.get("/runtime.json").json()["dashboard"] is True
        assert client.get("/api/status", headers={"host": "attacker.invalid"}).status_code == 400
    with TestClient(create_app(tmp_path), client=("203.0.113.4", 1234)) as client:
        assert client.get("/dashboard").status_code == 404
    with TestClient(create_app(tmp_path, public_only=True), client=("127.0.0.1", 1234)) as client:
        assert client.get("/dashboard").status_code == 404
        assert client.get("/runtime.json").json()["dashboard"] is False
        assert client.get("/", follow_redirects=False).headers["location"] == "/history"


def test_tailscale_ingress_support(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    origin = "https://station-node.example-tailnet.ts.net"
    app = create_app(tmp_path, tailnet_origins=(origin,))
    with TestClient(app, client=("127.0.0.1", 1234)) as client:
        r = client.get("/api/status", headers={"host": "station-node.example-tailnet.ts.net"})
        assert r.status_code == 200
        assert r.headers["x-robots-tag"] == "noindex, nofollow, noarchive"
        assert r.headers["cache-control"] == "no-store"
        assert (
            client.get(
                "/runtime.json", headers={"host": "station-node.example-tailnet.ts.net"}
            ).json()["ingress"]
            == "tailnet"
        )

        r_origin = client.get(
            "/api/status",
            headers={
                "host": "station-node.example-tailnet.ts.net:443",
                "origin": "https://station-node.example-tailnet.ts.net:443",
            },
        )
        assert r_origin.status_code == 200

        r_bad_origin = client.get(
            "/api/status",
            headers={
                "host": "station-node.example-tailnet.ts.net",
                "origin": "https://attacker.com",
            },
        )
        assert r_bad_origin.status_code == 403

        r_redir = client.get(
            "/",
            headers={"host": "station-node.example-tailnet.ts.net"},
            follow_redirects=False,
        )
        assert r_redir.status_code == 307
        assert r_redir.headers["location"] == "/now"

        assert (
            client.post(
                "/api/unknown",
                headers={"host": "station-node.example-tailnet.ts.net"},
            ).status_code
            == 403
        )

    with TestClient(app, client=("203.0.113.4", 1234)) as remote:
        assert (
            remote.get(
                "/api/status", headers={"host": "station-node.example-tailnet.ts.net"}
            ).status_code
            == 403
        )

    with TestClient(app, client=("::1", 1234)) as ipv6_loopback:
        assert (
            ipv6_loopback.get(
                "/api/status", headers={"host": "station-node.example-tailnet.ts.net"}
            ).status_code
            == 200
        )

    with TestClient(app, client=("100.64.0.42", 1234)) as tailscale_ipv4:
        assert (
            tailscale_ipv4.get(
                "/runtime.json", headers={"host": "station-node.example-tailnet.ts.net"}
            ).json()["ingress"]
            == "tailnet"
        )

    with TestClient(app, client=("fd7a:115c:a1e0::42", 1234)) as tailscale_ipv6:
        assert (
            tailscale_ipv6.get(
                "/runtime.json", headers={"host": "station-node.example-tailnet.ts.net"}
            ).json()["ingress"]
            == "tailnet"
        )

    with TestClient(create_app(tmp_path), client=("127.0.0.1", 1234)) as default:
        assert (
            default.get(
                "/api/status", headers={"host": "station-node.example-tailnet.ts.net"}
            ).status_code
            == 400
        )


def test_tailnet_origin_configuration_is_exact(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    for value in (
        "http://station-node.example-tailnet.ts.net",
        "https://station-node.example-tailnet.ts.net/path",
        "https://station-node.example-tailnet.ts.net.evil.example",
        "https://user@station-node.example-tailnet.ts.net",
    ):
        with pytest.raises(ValueError):
            create_app(tmp_path, tailnet_origins=(value,))


def test_tailnet_duplicate_authority_headers_are_rejected(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    app = create_app(
        tmp_path,
        tailnet_origins=("https://station-node.example-tailnet.ts.net",),
    )
    with TestClient(app, client=("127.0.0.1", 1234)) as client:
        assert (
            client.get(
                "/api/status",
                headers=[
                    ("host", "station-node.example-tailnet.ts.net"),
                    ("host", "station-node.example-tailnet.ts.net"),
                ],
            ).status_code
            == 400
        )


def test_an_unknown_page_answers_with_the_app_and_a_404_while_apis_keep_json(tmp_path):
    # K-17 (29 Sept 2026): an unknown path answered JSON, so the app's own
    # "Page not found" was reachable only by in-app navigation.
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    page = {"accept": "text/html,application/xhtml+xml"}
    with TestClient(create_app(tmp_path), client=("127.0.0.1", 1234)) as client:
        response = client.get("/no-such-page", headers=page)
        assert response.status_code == 404
        assert response.text == "<html>fixture</html>"
        assert client.get("/settings", headers=page).status_code == 200
        for path, headers in [
            ("/no-such-page", {}),
            ("/api/no-such-route", page),
            ("/assets/missing.js", page),
        ]:
            response = client.get(path, headers=headers)
            assert response.status_code == 404
            assert response.headers["content-type"].startswith("application/json")
            assert "detail" in response.json()


def test_stack_sections_are_pages_of_the_same_app_with_the_same_gate(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    with TestClient(create_app(tmp_path), client=("127.0.0.1", 1234)) as client:
        for path in ("/stack/memory", "/stack/quick-setup", "/stack/listening-md"):
            assert client.get(path).text == "<html>fixture</html>"
    with TestClient(create_app(tmp_path), client=("203.0.113.4", 1234)) as client:
        assert client.get("/stack/memory").status_code == 404
    with TestClient(create_app(tmp_path, public_only=True), client=("127.0.0.1", 1234)) as client:
        assert client.get("/stack/memory").status_code == 404


def test_the_remote_page_and_its_shortcut_reach_loopback_and_the_tailnet_only(tmp_path):
    # Khipu Remote is a view of this same app: the desk's own gate decides who may open it.
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    (tmp_path / "remote.webmanifest").write_text('{"start_url": "/remote"}')
    origin = "https://station-node.example-tailnet.ts.net"
    tailnet = {"host": "station-node.example-tailnet.ts.net"}
    app = create_app(tmp_path, tailnet_origins=(origin,))
    with TestClient(app, client=("127.0.0.1", 1234)) as local:
        assert local.get("/remote").text == "<html>fixture</html>"
        manifest = local.get("/remote.webmanifest")
        assert manifest.status_code == 200 and manifest.json()["start_url"] == "/remote"
    with TestClient(app, client=("100.64.0.42", 1234)) as phone:
        assert phone.get("/remote", headers=tailnet).status_code == 200
        assert (
            phone.get(
                "/remote", headers=dict(tailnet, origin="https://elsewhere.example")
            ).status_code
            == 403
        )
    with TestClient(app, client=("203.0.113.4", 1234)) as stranger:
        assert stranger.get("/remote").status_code == 404
    public = create_app(tmp_path, public_only=True)
    with TestClient(public, client=("127.0.0.1", 1234)) as local:
        assert local.get("/remote").status_code == 404
