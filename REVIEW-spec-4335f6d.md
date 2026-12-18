# Spec re-review: g2-glasses-status-endpoint phase 1 (inventory delta) at 4335f6d

Row: qitem-20261218181018-b407e0291ac3e0c5
Rev: 4335f6d (parent 9c584c8, which is main; 0eee0e3 is an ancestor)
Scope: openspec text only. `git show --name-only 4335f6d` = 3 files:
`openspec/changes/g2-glasses-status-endpoint/{proposal.md,specs/dashboard/spec.md,tasks.md}`.
The 0eee0e3..4335f6d diff is 6 files (the other three are 9c584c8's archive wording
and container-store task 5.1, already PASSed at 9c584c8).
Verdict: CHANGES NEEDED.

## Round-1 blocker (0eee0e3, REVIEW-spec-0eee0e3.md at 0f603e0): closed in substance

The spec now names one owner (owner A): the observe tick. `specs/dashboard/spec.md`
("Glasses Status Body", the "Who owns the last good inventory and the time stamp"
paragraph) says the tick builds the stripped list, pushes `inventory`,
`inventory_ok` and `inventory_ts` together, pushes the last good list with
`inventory_ok` false on a failed tick read (never `[]`), and `[]` + false before
the first success. The endpoint serves that triple as-is, makes no inventory
read, keeps no list of its own, and its 30 s TTL applies to its own live reads
only. `age_s` is this call's time minus the last successful read time (oldest
`inventory_ts` across bots; no bots -> since the server read; null before any
success). The failed-read scenario is rewritten to the tick push, and task 4.9
points at the "Inventory adds no new mod call" scenario for the call-count guard
instead of repeating it. The proposal cost row no longer says "live read cached
30 s". The namespaced-id and namespaced `effective_inventory` wording is carried
through.

`openspec validate g2-glasses-status-endpoint --strict` rc=0 at 4335f6d;
`openspec validate --all --strict` = 38 passed, 7 failed (45) — same baseline as
at 9c584c8.

## Blocker: the fields the spec adds to the at-a-glance contract are not under it

`specs/dashboard/spec.md:35` — the response list opens "`GET /api/glasses/status`
MUST return:" with the top-level fields `status_line`, `server`, `bots`,
`alerts`, `age_s`. The new contract words `inventory_ok` and `inventory_ts`
appear in the list of `bots` entries at :42 and in the prose below, but neither
is a member of the response shape the sentence requires.

1. **`inventory_ts` has no home.** The prose at :85-89 says "the snapshot carries
   `inventory_ts`" and makes `age_s` depend on "the oldest `inventory_ts` among
   the bots' entries", but the `bots` field list at :42 does not list it, and
   `inventory_ts` is not named among the required response fields at all. An
   implementer reading "MUST return:" gets `age_s` with no way to compute it,
   and a contract test over the required field set cannot find it. Either give
   it a field (`bots[].inventory_ts`, adding it to the :42 list) or say where the
   endpoint reads it from (`shared_state.snapshot()["bots"][name]["inventory_ts"]`,
   the same way the snapshot path is named for `inventory` at :58-62).
2. **`inventory_ok` is in the field list but not described as a bot field.**
   :50-52 lists it at top level with "whether the newest observe tick's
   inventory read succeeded", while :72-80 and the failed-read scenario (:136-145)
   say the tick pushes it per bot and the endpoint sets the top-level value from
   "the newest tick push". With several bots there is one top-level value and
   several per-bot ones; the field list does not say the per-bot push value is
   carried, and :42 does not list it on the bot entry. It reads as optional
   ambiguity, not a stated rule — name it in both places (the pushed
   `bots[].inventory_ok`, and the top-level aggregate rule which is already
   there: false when the newest push has it false).

One defect, two fields: the words are present and the mechanism is right, but the
"MUST return" shape at :35 does not carry what the mechanism needs. Same class
as the round-1 finding — the new wording is added beside the existing list
rather than into it. Fix them in the Glasses Status Body requirement and the
matching fields of the response shape.

## Non-blocking

- `age_s` at :47-50 says "the bot data in this response (glance and inventory)"
  while :87-90 defines it as the oldest `inventory_ts` across bots (or since the
  server read with no bots). When the observe tick is older than the glance
  refresh, `age_s` reports the tick's age; when a bot's glance refreshed and its
  `inventory_ts` is null, the "null before any success" rule wins over the
  glance time. One sentence in Glasses Status Body could say `age_s` takes the
  older of the glance and inventory reads instead of explaining only the
  cache-hit path at :194-196.
- :144-145 "before any read has succeeded, `inventory` is `[]`, `inventory_ok`
  is false and `age_s` is `null`" — this is the pre-first-success state; it is
  consistent with :78-80. No change needed; noted so the code round can assert
  it directly.

## Contract checks done at 4335f6d

- `agent/agent.py:5414-5429`, `:5435-5458` (the `_observe` push) and
  `agent/dashboard/state.py:29-33` (`push_bot_snapshot`) still push `inv.get("inventory", [])`
  with no `inventory_ok` / `inventory_ts` — that is the code this spec change
  authorises; the delta says the tick owns them, so nothing is inconsistent at
  this rev (code starts on PASS).
- All `age_s` / `inventory_ok` / `inventory_ts` mentions in the delta were read
  against `specs/dashboard/spec.md` (:35-96, :136-145, :188-250) and against
  `tasks.md` 2.6 and 4.9; the two files agree with each other.
- Detached worktree `/tmp/rev-4335f6d` was created for this review and removed
  before commit. Reviewer branch untouched except this file.
