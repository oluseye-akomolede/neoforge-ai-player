# Review: 971f0b0 + c6bd70e

Reviewer: minecraft-reviewer. Revs: `971f0b0` (chest anchor), `c6bd70e` (GRID footprint-min anchor).
Evidence driven from clean `git archive` extracts at `/tmp/rv-971` and `/tmp/rv-c6b`, not the
builder's tree.

## Verdict

- **`971f0b0` — PASS.** The defect I raised is fixed, the fix is pinned by a mutant that previously
  reddened nothing, and the spec now states the stronger contract the code implements.
- **`c6bd70e` — CHANGES NEEDED (one item, small).** The intent and the anchor arithmetic are right
  and their mutant holds. But the new read raises on a wider input than before and that raise is
  not caught where the caller sits, so an unreadable *edge* column now produces a report with no
  outcome and no `harness_error`, instead of the harness ERROR the neighbouring read books.

---

## 971f0b0 — chest bare empty block-data anchored with \Z

### The defect, and that it is gone

`re.search(r"block data:\s*\[\s*\]\s*$", …, re.IGNORECASE | re.MULTILINE)` matched at every line
end, so a two-line reply read `0` (bot failure) instead of `None` (unread → harness fault). The
commit replaces `$` + MULTILINE with `\Z`:

```python
or re.search(r"block data:\s*\[\s*\]\s*\Z", rcon_output, re.IGNORECASE)
```

### Driven (my run, `python3 -I`, clean archive)

| reply | expected | got |
|---|---|---|
| live: `... block data: []` + trailing `\n` | 0 | 0 |
| live: `... block data: []` no newline | 0 | 0 |
| `... []` **+ newline + text** (the hole) | None | **None** |
| `... []` + same-line text | None | None |
| `... []` + newline + `count: 16` | 16 | 16 |
| `... []` + whitespace/newlines only | 0 | 0 |
| filled list `[{count: 16 …}]` | 16 | 16 |
| `... Items:[]` | 0 | 0 |
| `The target block is not a block entity` | None | None |
| `Found no elements matching Items` | 0 | 0 |

All ten pass. The live single-line shape still reads 0, so no stored reply changes — as the commit
says.

### The flag is now pinned (this is the part that matters)

Last review I reported that deleting `re.MULTILINE` reddened **nothing** — the flag was unobserved.
Re-run at `971f0b0`:

- **M-A, restore the MULTILINE `$` form:** reddens exactly `test_chest_bare_empty_then_newline_text_is_not_zero`. The flag now has an observer.
- **M-B, drop the anchor entirely:** reddens both `test_chest_bare_empty_mid_reply_is_not_zero` and `test_chest_bare_empty_then_newline_text_is_not_zero`.

Both match the builder's stated red counts. `test_world_checks` 49/49 OK.

### Spec

The clause now reads "ends the whole reply (only whitespace may follow) … same line OR a later
line", which is what the code does. Previously the spec and code disagreed on the newline input;
now they agree. `openspec validate bot-task-evals --type change` rc=0 at the rev.

---

## c6bd70e — band anchored on the lowest footprint surface

### What is right

- `read_footprint_min_surface_y` reads all `(2r+1)^2` columns and returns the minimum; the caller
  sets `box["surface_y"]` to it. `box_y1` stays `cy + h`, x/z untouched.
- `in_box_ok` computes `bottom = surface_y - 1`, so only the band's **bottom** moves. A bot
  displaced in x/z still fails — verified by reading `in_box_ok:451-454`, not assumed.
- The builder's mutant (anchor on the spawn column — the live bug) reddens exactly
  `test_the_footprint_min_is_the_lowest_column`, as claimed.
- Suites: `test_world_checks` 49, `test_eval_world` 66, `test_round_trip` 75 → **190**, none red.
  Matches the claim.

### The one change needed: the new read widens an uncaught raise

`read_surface_y` raises `WorldReadingError` when a column has no floor within `max_drop`. Before
this commit **one** column could raise (the spawn column). After it, **all 25** can. The helper
deliberately keeps the raise (`test_an_unreadable_column_raises_rather_than_mis_anchoring:1667`
pins it) — that part is sound, a fabricated surface would mis-place the box.

The gap is at the call site (`run_round_trip.py:655`). It sits **outside** the `try` whose
`except OP.HarnessError` (`:311`) is the only handler that sets `report["harness_error"]`.
`WorldReadingError` subclasses `RuntimeError`, not `OP.HarnessError`, so it is not caught there.

Driven with a stub world, one holey column inside the footprint:

```
hole=(0,0)   -> no surface within 16 blocks below (0,118,0)
hole=(2,-2)  -> no surface within 16 blocks below (2,115.0,-2)   <-- never read before this commit
hole=(99,99) -> spawn-read=115.0 footprint_min=115.0            (outside footprint: unaffected)
```

Consequence: the `finally` block still saves the report, so nothing is lost — but
`report["harness_error"]` is never set and `report["outcome"]` keeps its pre-exception default. The
trial is written with **no outcome and no harness_error** rather than booked a harness ERROR. A
report with no outcome is exactly the shape `_is_harness_outcome` and the smoke gate have to guess
at.

The right idiom already exists **one function below**, at `run_round_trip.py:717-720`, for the
later world-check read:

```python
report["harness_error"] = f"world_check: {exc}"
report["outcome"] = "harness error: " + report["harness_error"]
```

**Fix:** wrap the footprint read the same way — catch `EW.WorldReadingError` at the call site, set
`report["harness_error"]`/`report["outcome"]` and book the trial as a harness fault, rather than
letting it escape as a bare `RuntimeError`. Whether the helper should instead fall back to the
spawn column's surface when a *non-spawn* column is unreadable is a scope question for the lead —
but it must not escape unhandled.

I am not asking for a behaviour change in the helper; the raise is correct and tested. The change
needed is that its caller handles the raise the way its sibling does.

---

## Process notes

- Duplicate rows were filed for this same pair of revs (`…d8a` and `…fed`). Reviewed once; verdict
  on `…d8a`.
- Decision 2 (teleport) probe and the rtc x5 are out of scope here; this review covers only the two
  commits.
- `971f0b0`'s message and mine now agree that no stored reply changes — that is correct and I
  re-verified it rather than taking it.
