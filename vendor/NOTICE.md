These local development wheels compose the existing Earworm and Akousmata implementations. Upstream license notices are preserved in licenses/ and in wheel metadata where provided. compatibility.json identifies exact wheel bytes and the source baseline; these are not published releases. Keep these files together. npm and uv lockfiles identify the remaining dependency set.

The former GERM browser wavetable preview was removed during the Station audit.
The historical MPL-2.0 licence remains in `vendor/licenses/germ-LICENSE`; there is
no copied wavetable implementation in the current frontend.
 The bundled Natural Earth 1:110m land outline is public
domain; source and terms are recorded in `docs/public-delivery.md`.

The current cohort is akousma 0.11.1, Akousmata 0.10.2 and AKOÚŌ contract 0.13.2.
`compatibility.json` and `SHA256SUMS` pin the active bytes; the generated
`package-payloads.json` supports installed-file checks. The earlier active
cohort is preserved in a private rollback package set. Older 0.8.1
archives retained here are historical inputs and are not selected by uv sources.
