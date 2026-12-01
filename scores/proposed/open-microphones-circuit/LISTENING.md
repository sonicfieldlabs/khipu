# Open microphones

Attend to each window as situated, partial evidence. Describe audible texture and change in time,
and keep the identity, the cause and the place of what sounds uncertain. Say what cannot be
established. Do not transcribe speech, and name no speaker.

```khipu-circuit-v1
{
  "contract": "khipu/circuit-score/v1",
  "title": "open microphones, a circuit",
  "purpose": "publication",
  "stations": [
    "locustream_1010",
    "locustream_2588",
    "locustream_1693",
    "locustream_1695",
    "locustream_274"
  ],
  "listening": {
    "model_id": "instruct",
    "route_preset": "basic",
    "seconds": 10.0,
    "max_new_tokens": 640
  },
  "rules": {
    "dwell_min": 1,
    "dwell_max": 3,
    "cooldown": 3,
    "pattern": "daylight",
    "max_depth": 1,
    "sounding": true,
    "max_failures": 3
  },
  "bounds": {
    "max_steps": 12,
    "max_relistens": 4,
    "max_generations": 2,
    "session_windows": 40
  },
  "decider": {
    "provider_id": "akouo",
    "allowed_actions": ["stop", "relisten", "switch_source", "generate"]
  }
}
```
