# Security Policy

## Supported Versions

Security fixes target the current `main` branch and the latest tagged release.
Older release lines receive fixes only when explicitly announced.

## Reporting a Vulnerability

Please report security issues privately to Sonic Field Labs
(`contact@sonicfield.org`) before public disclosure. Include the affected
commit, local configuration, reproduction steps, and whether raw audio,
credentials, or private listening traces can be exposed.

## Local-First Boundaries

- Khipu binds to loopback (`127.0.0.1`) by default. Direct LAN or public peers
  are refused; Khipu Remote reaches Khipu only through an explicitly configured
  HTTPS `--tailnet-origin` proxy.
- State-changing owner requests require matching `X-Khipu-Workspace` and
  `X-Khipu-Generation` headers from `/runtime.json`, and credential, spending,
  and paid-probe changes are accepted only from the local machine.
- Khipu stores no provider credentials on disk in any repository; credential
  writes forward to Oída's local secret store and never read secrets back.
- Radio audio never leaves the computer through the relay, and sessions marked
  private are never handed off.
