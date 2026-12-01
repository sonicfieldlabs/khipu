# Owner health and recovery

The supervisor owns Khipu (internally named `station`), Oída, GERM and
Akousmata child processes. Startup requires the selected workspace generation;
owners also prove their binding. A matching PID/start token/command digest means
`owned_alive`, not successful inference. Stop/recovery authority applies only to
those recorded children, not arbitrary processes occupying a port.

Cosmoaudition is an external observation service. Its configured connection now
appears separately with `management: external`, `health: not_observed`, no
workspace binding and no supervisor restart authority. Missing or stale signals
must retain their typed states; neither process existence nor zero is a fallback.

Optional ACE and research manifest paths must be existing absolute files in the
supervisor configuration. `germ_research_profile` is `general` unless explicitly
set to `noncommercial_research`. Ambient deployment variables and the ambient
Cosmo owner URL are removed before constructing the selected environment.
Deployment shape is checked before queueing; artifact digests are checked again
inside the provider. A structural preflight is not a successful load.

## Not established by these checks

1. That a running candidate is the one that was built: the runtime identity covers the Python
   source on disk when the app is constructed, not every loaded byte.
2. That an optional ACE or research deployment loads and answers. A structural preflight checks
   its shape; only a bounded canary against retained evaluations admits it.
3. That startup, refusal, cancellation, timeout, crash, restart and recovery leave no orphaned
   action under a given candidate. Check outstanding jobs, process groups, resource leases and
   source grants before saying so.
4. That Cosmoaudition is fresh. Its contract is probed separately, and the supervisor is never
   given authority over that external service to make it look healthy.
