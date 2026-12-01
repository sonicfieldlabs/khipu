"""Build a synthetic cached example through Oida's public loopback HTTP API.

Start a stub gateway with AKOUSMATA_PATH set to --store. Never target a real store.
The generator refuses a nonempty store, submits only its own synthetic file and
publishes selected metadata through Akousmata's existing grant/projection helpers.
"""

import argparse
import hashlib
import json
import math
import os
import struct
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import akousma
from akousmata_app import publication, records
from jsonschema import Draft202012Validator


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Gateway redirects are not allowed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("web/public/demo"))
    args = parser.parse_args()
    url = urlsplit(args.gateway)
    if (
        url.scheme != "http"
        or url.hostname not in ("127.0.0.1", "localhost", "::1")
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path not in ("", "/")
    ):
        raise ValueError("Use an unauthenticated loopback gateway root")
    store_path = args.store.resolve()
    os.environ["AKOUSMATA_PATH"] = str(store_path)
    opener = build_opener(NoRedirect)
    with opener.open(args.gateway.rstrip("/") + "/health", timeout=5) as response:
        health = json.loads(response.read(131072))
    if health.get("profile") != "stub" or health.get("engine", {}).get("profile") != "stub":
        raise ValueError("The cached example requires a verified stub gateway")
    store = akousma.AkousmataStore(store_path)
    try:
        if store.conn.execute("SELECT COUNT(*) FROM akousmata").fetchone()[0]:
            raise ValueError("Use a fresh demonstration store, never an existing library")
        out = args.out.resolve()
        out.mkdir(parents=True, exist_ok=True)
        audio = out / "pulse.wav"
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(
                b"".join(
                    struct.pack(
                        "<h",
                        round(
                            4000
                            * math.sin(2 * math.pi * 440 * i / 16000)
                            * min(1, i / 320, (64000 - i) / 320)
                        ),
                    )
                    for i in range(64000)
                )
            )
        boundary = "listeningstack-synthetic-file"
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="pulse.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
            + audio.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        with opener.open(
            Request(
                args.gateway.rstrip("/") + "/upload",
                data=body,
                headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
                method="POST",
            ),
            timeout=15,
        ) as response:
            uploaded = json.loads(response.read(16384))
        submitted_path = uploaded.get("path")
        if not isinstance(submitted_path, str):
            raise ValueError("Upload returned no usable file reference")
        request = Request(
            args.gateway.rstrip("/") + "/gateway/listen",
            data=json.dumps(
                {
                    "path": submitted_path,
                    "route_preset": "basic",
                    "source_type": "file",
                    "source_label": "Synthetic pulse",
                    "raw_audio_policy": "external_ref",
                    "remember": True,
                    "tags": ["synthetic-fixture", "stub-pass"],
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(request, timeout=120) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Oversized gateway response")
        result = json.loads(raw)
        rid = result.get("akousma_id")
        event = result.get("listening_event", {})
        if (
            result.get("contract") != "oida/gateway/v0.6"
            or result.get("status") != "complete"
            or not rid
            or not event.get("id")
        ):
            raise ValueError("Gateway did not retain the expected complete run")
        source = store.get(rid)
        if source is None:
            raise ValueError("Gateway and builder do not share the selected store")
        Draft202012Validator(akousma.load_schema()).validate(source)
        records.set_consent(
            store, rid, "owned", "Synthetic demonstration file generated by this script."
        )
        publication.grant(store, rid, ["summary", "tags", "provenance", "audio_metadata"])
        clean = publication.public_record(store, rid)
        now = datetime.now(UTC)
        snapshot = {
            "contract": "listeningstackweb/snapshot/v1",
            "snapshot_id": "stub-" + rid,
            "source_time": source["created_at"],
            "records": [clean],
            "run": {
                "ref": event["id"],
                "record_ref": rid,
                "engine": "stub",
                "gateway_contract": result["contract"],
            },
            "stages": {
                "reception": "cached",
                "listening": "cached",
                "voicing": "unavailable",
                "composing": "unavailable",
                "condensing": "cached",
            },
        }
        data = (json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n").encode()
        (out / "snapshot.json").write_bytes(data)
        manifest = {
            "contract": "listeningstackweb/cache-manifest/v1",
            "snapshot": "snapshot.json",
            "sha256": hashlib.sha256(data).hexdigest(),
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(days=30)).isoformat(),
            "policy_revision": "synthetic-selected-metadata/v1",
            "audio": {
                "file": "pulse.wav",
                "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                "permission": "synthetic-demonstration",
                "description": "A four-second digital 440 Hz sine tone with short amplitude ramps. No physical capture.",
            },
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(
            json.dumps(
                {
                    "record_ref": rid,
                    "run_ref": event["id"],
                    "canonical_schema_valid": True,
                    "public_projection_matches": clean == publication.public_record(store, rid),
                    "snapshot_sha256": manifest["sha256"],
                    "audio_sha256": manifest["audio"]["sha256"],
                    "execution": "Oida stub; no model or human listening claimed",
                }
            )
        )
    finally:
        store.close()


if __name__ == "__main__":
    main()
