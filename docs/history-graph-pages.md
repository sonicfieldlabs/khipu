# History graph pages

Execution detail at `/api/owner/history/executions/{kind}/{id}` returns `khipu/history-graph-page/v2`. Stored execution bodies and frozen History snapshots are not rewritten.

`child_limit` selects 1–200 entries (the UI uses 20); `child_offset` selects a position. `collection` names the array to expand. The response describes available collections, their counts, offset, limit, continuation, and a SHA-256 `revision`. Supply that revision on continuation or when opening a nested collection; a changed root returns 409 and the client offers a return to the first page. Omitting revision explicitly asks for the current independent read, preserving existing direct API links; it does not bind that read to an earlier page.

For chains, loops, and swarms, `children` is one typed stream: run occurrences in stored order followed by discovery occurrences in stored order. Counts include both kinds. A missing run occupies its original position and appears in `unavailable_children`; it does not shift later discoveries. Missing swarm agents are reported explicitly and `child_count_complete: false` means counts describe known children only. Agent membership is read in one SQLite read transaction.

The parent and selected child rows are projections. Embedded lists are empty until selected, with collection descriptors stating what was omitted. Open a run, discovery, or attention path to inspect its collections. Discovery defaults to `/candidates`, attention to `/decisions`, and runs to `/steps` when present. Other collections use JSON Pointer paths, including escaped dictionary keys and revision-bound array positions, for example `/candidates/0/evidence`. `collection_items` carries the selected page, including when its ancestor array is not expanded. No unselected reasoning paths are fetched. Scalar evidence is never silently shortened: an oversized page is refused with 413.

The UI's counts and progression show the current projection only. They are not whole-execution scientific counts. Links and collection controls provide the remaining evidence. A page change preserves the open reader; an access failure removes its private data and closes the dialog. An execution revision conflict offers a fresh first page.

## Bounds and authority

- Each stored root payload is limited to 8 MiB before JSON decoding; a swarm also has an aggregate 8 MiB source limit and at most 200 agents. Parent membership must still be inspected; this is bounded metadata work, not a claim of constant database cost independent of root size.
- Collections have at most 10,000 members. Projection traversal has at most 30,000 visited nodes and depth 32. Selected child payloads also have an 8 MiB source bound.
- A complete response is limited to 1 MiB, including collection metadata. Reducing the page limit can resolve a large page; a single oversized scalar requires a separately designed export rather than silent truncation.
- Root and selected child routing dependencies are carried internally to the final response check. Even off-page decisions can govern derived root text, so their IDs are retained for authority checking. At most 2,000 unique dependencies are admitted. Grants are not cached across requests and a prior page's permission is never reused.
- A revision binds root content and membership, not a transaction across independently changing run/owner stores. Selected children are read under current authority. Frozen artifacts remain the mechanism for an immutable multi-object comparison.

The History-specific store readers use SQLite `mode=ro` and do not create missing stores or recover/replay work. Incompatible, corrupt, or over-bound evidence is reported rather than mutated.
