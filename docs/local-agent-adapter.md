# A local agent's inscription adapter

A local agent can inspect Khipu’s inscription capabilities, available providers and models, scoped LISTENING.md state, immutable file revisions and retained works through `khipu.eco_bridge`. It can prepare a return and propose an explicitly selected execution. The client has no memory store and reads the current owner projection each time.

An identity label attributes research; it does not authenticate a new participant. The adapter operates as the trusted host’s owner. Model choice, source rights, profile application, transport admission and record custody remain with the existing owners. It does not add a server route or a second permission engine.

## Use from a trusted local host

Pass the numeric loopback origin, current workspace ID and generation from the local launcher to `EcoBridge`. DNS hosts, redirects, ambient proxies, userinfo and origin paths are refused. Every operation checks `/runtime.json`, sends owner headers and checks the returned workspace and generation before disclosing the response to its caller. A generation mismatch stops the call; it never reconnects automatically. The private returned payload is intended only for that local host.

`propose_execution(request)` is pure. The request requires one source or retained source reference, intent, provider, model, scope and an explicit Boolean retention choice. It returns immutable serialized bytes and a SHA-256 for inspection. To dispatch, the host calls `execute(proposal, expected_sha256=proposal.sha256, execute=True)`. Khipu assigns the operation identity and performs its existing checks. The client exposes no grant, adoption, transport-resume, Station-sharing or public-export operation.

Execution runs once. A timeout, a server failure or a changed generation after dispatch can leave the outcome unknown. The client reports that uncertainty without retrying. Use the existing owner operation records and transport reconciliation to determine what happened. A client digest identifies the proposal and is not a server operation receipt.

The command `python -m khipu.eco_bridge --help` lists read and preparation operations. JSON arguments arrive on stdin; `ECO_KHIPU_ORIGIN`, `ECO_KHIPU_WORKSPACE` and `ECO_KHIPU_GENERATION` supply the trusted context. There is no CLI execution operation. A host that offers execution must configure that Python call deliberately. This module is not a sandbox for an untrusted process with direct local filesystem or network access.

The module and its variables keep the name of the first agent it was written for (`eco_bridge`, `EcoBridge`, `ECO_KHIPU_*`); any local agent host can use it. Agents that only read and order listenings use the [MCP server](agent-mcp.md) instead.

## What is established

Tests exercise fixed routing, exact proposals, source-use withdrawal, prepared returns and generation races through the existing owner middleware. Synthetic provider tests establish the adapter's mechanics, not a model's work. Installing Khipu does not offer the adapter to any host; that remains a separate, explicit step.
