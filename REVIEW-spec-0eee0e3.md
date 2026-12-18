# REVIEW — g2-glasses-status-endpoint wording fix at 0eee0e3

**Verdict: CHANGES NEEDED** (one coherence defect in the revised inventory
rules; the three round-1 blockers are otherwise closed).

Reviewed rev: `0eee0e3` (parent `be7f99b`), branch `minecraft-wt-deepseek`.
Row: `qitem-20261218171623-c12e8c8223003dcf`
(Re-review of the CHANGES NEEDED at `qitem-20261218165534-6f3ddea5951134d6`,
`REVIEW-spec-inventory-9a1de6d.md`).

Diff scope: 3 files, `openspec/changes/g2-glasses-status-endpoint/{proposal.md,
specs/dashboard/spec.md, tasks.md}`. No code touched. `openspec validate
g2-glasses-status-endpoint --strict` → valid, rc 0.

## Round-1 blockers: closed

- **B1 — count means two things.** Fixed. `specs/dashboard/spec.md:50-57` now
  says `inventory` is the **carried** read (`api.inventory(bot)`, NOT
  `effective_inventory`), `count` is the carried stack total across slots
  merged per item, `item` a namespaced id (`minecraft:cobblestone`). New
  scenario "Inventory is carried stock, not effective holdings" (105-108).
  Checked against the tree: `agent/api.py:214` `effective_inventory` is the
  carried+vault merged read; `agent/api.py:124` `inventory` is the carried
  one; `HttpApiServer.java:605` serves `bot.getCachedInventory()` for it;
  `BotPlayer.java:1052` builds the id with
  `BuiltInRegistries.ITEM.getKey(...).toString()` (namespaced).
- **B2 — which read is new work.** Fixed as a statement: source is the value
  `_observe` already pushes (`agent/agent.py:5417` `api.inventory`,
  `:5440` `"inventory": inv.get("inventory", [])` in `push_bot_snapshot`),
  no new mod call; new scenario "Inventory adds no new mod call" (217-221);
  task 2.6 rewritten, task 4.9 counts `api.inventory`/`api.effective_inventory`
  calls. The source claim is true of the tree. See the defect below for the
  case where no fresh push exists.
- **B3 — stale-age field unnamed.** Fixed: `age_s` in the body list
  (47-50), named in "Always Under One Second" (166-168) and its hanging-mod
  scenario (175-176), in tasks 3.2/4.3, and a provenance row in the
  proposal (94).
- **(a)/(b)/(c) from the round-1 note.** Namespaced ids pinned (97-101), the
  empty-list rule retold (61-63), proposal provenance row for `age_s`.

## Defect — the revised inventory rules contradict themselves in the case they add

Scope: `openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md`
lines 61-63 and 110-118; also 190-196 and 217-221.

The rev adds "or the pushed snapshot is stale past the TTL" to the failure
scenario (111-112) and, in the same scenario, requires `age_s` present and
`> TTL` (114) with the last good list kept (113). That much is consistent.
It is contradicted by the rule it has to satisfy:

1. **What `_observe` does on a failed read.** `agent/agent.py:5417-5418`
   (`_cached_inventory = inv.get("inventory", [])`) and `:5440`
   (`push_bot_snapshot(..., "inventory": inv.get("inventory", []))`): a
   failed or timed-out `api.inventory` yields `[]` from `api._get` (the
   dict has no `inventory` key), and `_observe` pushes that `[]` into the
   snapshot on the same tick. The snapshot therefore publishes the empty
   list on a failed read — which line 61-62 forbids:
   "once a read has succeeded it is never an empty placeholder (a failed
   read or a stale pass keeps the last good list rather than publishing
   `[]`)". The spec puts that rule on the endpoint while also (190-196,
   217-221) making the endpoint read the pushed value and add no mod call.
   One side has to own "keep the last good list": either the agent's push
   stops overwriting a good list with `[]`, or the endpoint keeps its own
   last-good list and the endpoint then needs a freshness signal.
2. **`age_s` has no source for the pushed value.** The scenario requires
   `age_s > TTL` when the pushed snapshot is stale (111-114), and the body
   (47-49) defines `age_s` as "seconds since the data in this response was
   last read successfully". The snapshot push carries no timestamp —
   `push_bot_snapshot` (`agent/dashboard/state.py:29`) stores the dict
   as-is, and `agent/agent.py:5435-5453` writes no time field — so the
   endpoint cannot compute the age of the pushed value from it. The
   endpoint's own cache clock could yield an age only if the endpoint
   itself made a read (which 193-196 and 221 forbid) or if the spec says
   the observe tick stamps its push. As written the `age_s > TTL` branch
   of the scenario is not implementable: `age_s` is top-level (one value
   per response, not per bot), while the staleness condition is per-bot
   ("the pushed snapshot is stale past the TTL", line 111-112).

Why it is blocking: these are not wording nits — they decide where the
last-good-list logic lives and whether the push must carry a timestamp.
Task 2.6 tells the implementer to "reuse the pushed value while it is
fresh under the 30 s TTL" from a snapshot that has neither a timestamp nor
a last-good guarantee, and the code tasks 4.9 are written to assert that
behaviour. Fix by picking one owner and stating it:

- (A, minimal) the observe tick keeps the last good inventory on a failed
  read and pushes it, and the endpoint's freshness check is its own cache
  clock over its own reads (state this in the Live Reads requirement so
  4.9's call-count assertion and 3.4's TTL reconcile); or
- (B) the endpoint keeps a last-good list and a last-success time seeded
  from its first read, and the "pushed snapshot is stale" branch is
  restated as a property of that clock (all bots or per bot — say which).

## Non-blocking

- **Proposal cost row is now stale.** `proposal.md:31` still reads
  "`inventory cost` | `/api/bots/{name}/holdings` reads the vault and the
  mod per request | live read cached 30 s". The after-column no longer
  matches the design: there is no inventory live read any more (pushed
  value). Update the row or drop it.
- **`effective_inventory` in scenario 221.** The "no `inventory` or
  `effective_inventory` request is issued" assertion is fine as a guard,
  but note the endpoint never has a reason to call it; task 4.9 already
  says the call count must not rise — keep one wording.
- **Line 62-63 vs 117.** "before the first successful read `[]` is the only
  value there is" (63) and "before any read has succeeded `inventory` is
  `[]` and `age_s` is `null`" (117) can be merged; not blocking.

## What checks out

- The `_observe` call sites the row quotes: `agent/agent.py:5417`
  (`inv = api.inventory(self.name)`), `:5440`
  (`"inventory": inv.get("inventory", [])` inside `push_bot_snapshot`,
  which starts at 5435). Correct at this rev.
- `openspec validate g2-glasses-status-endpoint --strict` rc 0 in the
  detached worktree at `0eee0e3`.
- No live spec (`openspec/specs/`) edit in this rev; the change delta only.
- Round-1 CHANGES NEEDED items B1, B2, B3 are closed (see above); the
  defect is new text added by this rev, not a re-opening of those.
