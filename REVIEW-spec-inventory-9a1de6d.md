# Spec review: g2-glasses-status-endpoint phase 1 at 9a1de6d (inventory delta)

**Verdict: CHANGES NEEDED** — two blocking wording points in the new
inventory paragraph, plus one inconsistency inside the already-shipped delta.

Reviewed rev `9a1de6d` "spec(g2-glasses-status-endpoint): inventory delta per
owner v2 order (deafa9b9) — live read, sorted, cached, failure keeps last
good list", on top of `256275a` (base `b24817a`), branch
`minecraft-wt-deepseek`. Detached worktree `/tmp/rev-9a1de6d`. The commit
adds 30 lines to `openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md`
(an inventory paragraph at :48-56 and three scenarios at :86-103, of which
`:86-91` is the listing scenario) and 5 lines
to `tasks.md` (task 2.6 at :31-35). `openspec validate
g2-glasses-status-endpoint --strict` prints "Change ... is valid".

## (1) Owner v2 order — covered as far as phase 1 goes

The owner's v2 order (`qitem-20261208175424-deafa9b9107f0d96`): "glance + bot
view + inventory first ... map and chests after", `view_text <= 300`.

- `status_line` + `server{up, players}` (glance), `bots[].view_text` and
  `bots[].inventory` are all required in the Glasses Status Body body list
  (:38-45) and in the "screen order" scenario (:99-103).
- `containers[]`, `map_png_url`, `actions[]`, `benchmark` are stated absent
  (:54-59, :101-102) — they belong to the later phase.
- The 300-char cap and its scenarios are unchanged from the 12-08 delta.

That part is correct.

## (2) Blockers in the new inventory wording

### B1 — `count` means two different things in the same sentence

Lines :48-51:

> `inventory` MUST list every item the bot holds, sorted by `count`
> descending then `item` ascending ... with `item` the item id the mod
> reports and `count` its stack total across slots.

The stock wording says "the bot's stack total across slots", i.e. carried
stacks. The same paragraph then says the source is "the bot's live inventory
read (the same read the agent already uses)", and task 2.6 names that read
`effective_inventory`. At this rev `effective_inventory`
(`agent/api.py:214`, `HttpApiServer.java:658-662`,
`BotPlayer.getEffectiveInventory` `BotPlayer.java:1515-1546`) is **carried +
vault, merged by item id**: its docstring says "the bot's REAL holdings" and
its rows are `{item, name, carried, vault, count}` where `count = carried +
vault`.

So as written the requirement points at a read that also adds vault stock to
`count`, which is not "stack total across slots" and not what the glasses
owner asked to see (the screen shows "what the bot sees nearby, and its
inventory"). Either:

- the inventory is the carried inventory only — then name the read
  (`api.inventory(bot)` / the `inventory` field of `_observe`, `agent.py:5415`
  pushes `inv.get("inventory", [])` into the snapshot) and say `count` is
  carried stacks across slots; or
- the inventory is effective holdings — then say so in the requirement (and
  pick the `count` definition to match, e.g. `carried + vault`).

The two halves must name the same source and the same quantity.

### B2 — "the same read the agent already uses" is already in the snapshot

`_observe` pushes `"inventory": inv.get("inventory", [])` into
`shared_state.push_bot_snapshot` every observe tick
(`agent/agent.py:5415,5440`), i.e. `api.inventory(bot)` is already in the
snapshot the handler is told to serve (`server.py:106-111`). The requirement
says the endpoint's inventory "MUST be the bot's live inventory read ... cached
per bot under the TTL" and "a failed read keeps the last good value". That is
fine as a contract, but the task list does not say which read is new work:
task 2.6 points at `effective_inventory`, which is a *new* mod call the
observe loop does not make (the holdings route uses it at
`server.py:143`). Pick one source (see B1) and say in task 2.6 whether the
endpoint adds a call or reads the pushed value, so the 30 s TTL in "Live
Reads Are Cached And Reuse Observe Data" and task 4.9 ("two calls inside TTL
-> one read", `tasks.md:65`) have a defined read to count.

## (3) Consistency with the rest of the delta and the live specs

- **The stale-age field is named nowhere.** "Always Under One Second" (:145,
  :154) and task 3.2 (`tasks.md:44-45`) require the payload to state the age
  of the stale data, but the Glasses Status Body field list (:38-46) has no
  field for it and no scenario names the key (e.g. `age_s` or `stale_age`).
  Task 4.3 (`tasks.md:57`) has to assert "an age" — a testable scenario needs
  the field name. This predates the inventory commit (12-08 delta) but it is
  in the same change and the same review.
- **No contradiction with live `openspec/specs/dashboard/spec.md`** (its
  `Bot Detail` requirement at :160-166 speaks of a full inventory grid on the
  browser dashboard; the glasses JSON is a separate shape) or with
  `openspec/specs/api-http/spec.md` (no glasses mentions). Good.
- **No secrets**: "No secrets in the payload" (:79-84) and the body's
  "MUST NOT contain secrets, tokens, API keys or internal hostnames" (:61-62)
  hold. The listener is a separate FastAPI app on 5001 with no token, per the
  lead ruling; no secret is needed in phase 1.
- **`_observe` uses `api.inventory` while `effective_inventory` is the
  holdings route's source** — both exist at this rev, so neither is a
  nonexistent referent; the problem is only that the spec names one and
  describes the other (B1).

## Non-blocking

- The inventory sentence "never an empty placeholder" and the failure
  scenario's "or `[]` if no read has ever succeeded" sit in tension: a bot
  with no successful read yet gets `[]`, which is the empty placeholder the
  MUST forbids. Say "never an empty list once a read has succeeded; before
  the first success `[]` is the only value" or drop either half.
- Scenario "Inventory lists the bot's items, most first" (:86-91) uses item
  ids `cobblestone` / `iron_ingot` bare; the mod reports namespaced ids
  (`minecraft:cobblestone`, as `HttpApiServer` does). Pin the exact form the
  mod reports (the inline JSON is an exact-equality assertion in 4.x tests).

## Verified at the rev

- `openspec validate g2-glasses-status-endpoint --strict`: "Change
  'g2-glasses-status-endpoint' is valid" (rc 0).
- `effective_inventory` exists at `agent/api.py:214`, `HttpApiServer.java:658`
  (case `"effective_inventory"`), `BotPlayer.java:1515` (carried + vault);
  `api.inventory` is used by `_observe` at `agent.py:5415`.
- The 9a1de6d commit touches only the two change files (+30 / +5).
- No new run of any test suite: this is a spec-only review.
