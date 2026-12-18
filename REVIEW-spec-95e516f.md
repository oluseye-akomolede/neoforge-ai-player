# REVIEW — g2-glasses-status-endpoint spec re-review round 5 at 95e516f

- Row: `qitem-20261218181347-ce99496735af34bf`
- Rev: `95e516f` (parent `b913254`), detached worktree `/tmp/rev-95e516f`
- Scope: one file, `openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md` (+7/-4). No code, no live spec.
- **Verdict: PASS**

## Round-4 blocker — closed

`spec.md:153-166`, `#### Scenario: Inventory failure is not an empty list`:

```
- WHEN the observe tick's inventory read for a bot fails
- THEN when the tick has a last good list, it pushes that list with
  inventory_ok false, and the endpoint serves it, never replacing it with []
- AND the endpoint's age_s keeps counting from the last successful read ...
- AND the failure is not cached as a value; the next observe tick reads again
- AND when the tick has no last good list (before any read has succeeded,
  including a failed first read after a restart), it pushes [] with
  inventory_ok false, and the endpoint serves [] with inventory_ok false;
  before any read has succeeded age_s is null
```

- The THEN is now scoped to "when the tick has a last good list". The
  "never `[]`" claim now reads "never replacing it with `[]`" — the endpoint
  serving the pushed list, not the endpoint producing an empty list.
- The `[]` case is only in the last bullet and now names the failed-first-read
  case explicitly, consistent with the in-memory rule at `:84-87` and the
  `[]` exception at `:94-95`.
- The `age_s` bullet and the not-cached bullet are unchanged and correct.
- Grep for `never` in the delta at `95e516f`: only `:91-92` (immutable swap),
  `:94` (no empty placeholder), `:102` (never-successful bots), `:156` (this
  scenario), `:179` (determinism), `:229` (server state). None repeats the old
  unconditional rule.

## Validation at 95e516f

- `openspec validate g2-glasses-status-endpoint --strict` → valid (rc 0)
- `openspec validate --all --strict` → 38 passed / 7 failed (45 items), same baseline as rounds 3 and 4
- `git diff --stat b913254..95e516f` → 1 file changed, 7 insertions(+), 4 deletions(-)

## Earlier rounds

Rounds 2–4 findings are closed and unchanged by `b913254..95e516f` except
within the scenario shown above: bots[] field list and aggregate (`:44-60`),
`age_s` older-of-two (`:52-57`, `:98-106`), provenance (`:78-95`), proposal
cost row, task 2.6.

## Housekeeping

`/tmp/rev-95e516f` removed at the end of the turn. Queue empty after this row.
