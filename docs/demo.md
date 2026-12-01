# Synthetic example provenance

The bundled WAV is a four-second, 440 Hz synthetic tone with short ramps,
16 kHz mono PCM. There was no microphone capture. Its sampled representation
has an 8 kHz Nyquist limit; that is not a capture-bandwidth measurement. The
Oída deterministic stub reports measured signal features without a model.
Browser playback provides a possible human access path, not proof of hearing.

`scripts/build_demo.py` uploads the fixture to an explicitly selected loopback
Oída gateway, checks that its engine profile is `stub`, requests a remembered
listening pass and validates the retained record through Earworm. It then uses
Akousmata's existing consent and publication APIs to approve this synthetic
record and export selected metadata. It never exports the raw stored record.
Run and record IDs, source time, hashes and expiry are in the bundled JSON files.

To regenerate, first start an Oída stub configured with a **new empty store** and
an isolated runtime/audio directory. Use that same store for the generator:

```sh
uv run --no-sync python scripts/build_demo.py \
  --gateway http://127.0.0.1:8766 \
  --store /absolute/path/to/new-empty-store
npm run build
```

The gateway must implement `/upload`, `/gateway/listen` and the stub profile
health declaration. The original fixture was exercised against installed Oída
0.10.0 with gateway contract v0.6 and retained schema 1.6.0. New runs produce new
IDs, times and digests. The generator refuses a nonempty store or a non-stub
profile; do not point it at a real archive. Generated runtime/store files belong
outside the public source tree. Voicing and Composing remain unavailable because
no generation or patch run is included.
