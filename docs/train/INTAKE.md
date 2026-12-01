# Private collection intake

Keep originals under the qualified encrypted volume's `intake/<collection-id>/`.
Supply a versioned private manifest of `Source` declarations through Train's intake
API. Each declaration needs collection-relative path, exact SHA-256, source family,
content parents, split, audio origin, provenance/rights basis, permitted exploration
and copy scope, restrictions and expiry. This API reads files; it never rewrites them.

Reserve whole independent families, sessions, overlaps and descendants before
expansion. At least 15% protected independent families is a later evaluation
requirement; report file/duration shares and small-family limits separately. This
version reports declared family share without certifying a future evaluation design.
No content in a reserved family may enter agent retrieval, playback or previews.

A declaration is accountable source information, not automated rights clearance.
Bring consent/licence evidence and capture context. Reviewer input has its own use,
attribution, payment and withdrawal agreement before another person's review is
recorded. Radio/research samples and Jev-derived content remain restricted.

Technical admission accepts bounded PCM16 WAV only. Changed hashes, missing retained
inputs, path traversal, symlinks, duplicate bytes (within an action and against every
saved source) and mixed-parent splits are refused. Paths are plain names under their
named collection: `.`, `..`, empty segments, backslashes and absolute paths are refused
at intake and again whenever the audio is read.
For a failed multi-item action, inspect saved source declarations before retrying the
same key: writes are individually idempotent and partial intake is not whole-batch
atomicity. New raw/audio formats require their own adapter; do not transcode silently.
