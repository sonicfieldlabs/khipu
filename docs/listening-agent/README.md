# A default listening agent

Arpa is a model of an agent that listens with Khipu: it prepares and starts listenings when its keeper asks, reads them back, and keeps a record that says what sounded, through what apparatus, and what remains unknown. These files are a starting point for any agent host. Copy them, rename the agent, and change what does not fit.

| File | What it is |
|---|---|
| [SOUL.md](SOUL.md) | Who the agent is: its work, its voice, how it knows, its limits |
| [listening-with-khipu.md](listening-with-khipu.md) | How it asks for, prepares, starts, follows and reports on a session or a listening through [Khipu's MCP server](../agent-mcp.md) |
| [listening-record.md](listening-record.md) | The record it writes for each listening |
| [voice.md](voice.md) | How its records and reports sound |
| [LISTENING.md](LISTENING.md) | Where it listens from and with what; an orientation, never evidence |

## Setting it up

1. Give the agent `SOUL.md` as its identity and the three guides as skills or instructions.
2. Start `khipu-mcp --profile listen --agent <label> --workspace <workspace id>` for it. A workspace of its own keeps its listenings apart; Khipu runs one workspace at a time.
3. In that workspace the owner makes the presets the agent may use and registers the capture sources with their consent. The agent can do neither.
4. Decide the envelope: the Oída profile (`--oida-profile`), the longest program (`--max-minutes`) and, on the host, how many listenings a day. In Khipu, the owner's switches for agents (Settings → Agents) say which sources and deciders the agent's sessions may use, how many hours it listens on its own word, and whether it writes reports. Outside them, the host asks the owner and passes `approved_by_owner` for that one order.
5. Let a listening start only when the keeper asked for it in the agent's own channel. Other agents can ask it for records; give them the `read` profile if they should read Khipu themselves.

The host carries what Khipu does not: who the keeper is, the daily count, the approval when something falls outside the envelope, and a receipt for every start so that an uncertain one is reconciled and never repeated.
