# Runtime dependencies

Khipu selects akousma 0.11.2, Akousmata 0.10.3 and AKOUO contract 0.13.2 through `uv.lock`. The generated [local package guide](local-packages.md) and `vendor/compatibility.json` identify the exact unpublished wheel bytes and their reviewed source inputs. Verify `vendor/SHA256SUMS` before installation.

Package versions do not renumber protocols. AKOUO 0.13.2 declares `akouo/v0.10`; Oída's existing gateway retains its `akouo/v0.9` host profile. Earworm's default record schema remains 1.6, with separate opt-in 1.7–1.9 contracts. The [research context contract](research-context.md) adds an Oída-owned optional reference wrapper, without replacing those acoustic or custody contracts.

Install the private Khipu wheel separately from the public core/full installer profiles. The public installer contains no Khipu profile or application package. Keep all private host integration configuration with this repository or outside Git.

Owner interpreters and endpoints remain explicit. Package installation does not select a running owner, migrate data, enable a provider or qualify a model. Keep credentials, model weights, generated media and evaluation receipts outside source repositories. Any owner artifact change requires matching wheels, locks, checksums and compatibility records.
