# Sanitized retained replay fixture

`timeline.retained.sanitized.json` derives from a local, retained two-cycle Library-loop
package, with 103 events. The source timeline SHA-256 is
`7e40975fdc9075c50e14f8d730e67c06cd2d36db5309376b061de828d1da377f`.

Sanitization preserves event vocabulary, native clocks, numeric facts and relationships.
Identifiers and other non-vocabulary strings are replaced with deterministic SHA-256
aliases; content/audio references are removed. Evidence locators become anonymous event
IDs, and positions/counts are finalized after sanitization. No audio, record summaries,
source labels, prompts, owner paths or credentials are included. The resulting string
vocabulary was inspected before saving.

`tests/parity.test.ts` compares reduction through paged Live, History and frozen event
replay. This is retained-trace reader evidence; it does not constitute a new live producer,
provider, sound-quality or runtime-restart qualification. Python package-export tests
separately verify that the actual exporter freezes the finalized History timeline.
