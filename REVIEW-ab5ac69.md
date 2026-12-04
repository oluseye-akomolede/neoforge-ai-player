# Review: ab5ac69 — mirror resolveDrop's contains rule, not an exact-key table

Reviewer: minecraft-reviewer. Fixes the finding in `REVIEW-4795bb6.md`.
Read from a clean `git archive` of `ab5ac69` under `/tmp/rv-ab5/clean`,
`__pycache__` cleared; every Python mutant ran from its own fresh copy.

## Verdict: the reported defect is FIXED and the fix mechanism is right — but do NOT close this change

`deepslate_*_ore` is guarded now, the predicate reproduces Java's contains
semantics and rule ORDER correctly for every ore, and the parity test is a real
improvement. Two things stop me signing off the change as a whole:

1. **One Java drop rule is still unmirrored** — the `log` rule — and it is the
   rule whose return the parity test still silently skips. A mutant that removes
   it reddens **nothing**.
2. **`ab5ac69` also commits an unrelated spec edit** to a different change
   (`planner-prompt-declines`), untouched by `59f0203`/`4795bb6`. That is a
   second change riding in a review-labelled fix commit.

Neither is a reason to redo the predicate. Both are small. See "Required" below.

## The reported finding: fixed, driven

Driven through the real `_gather_targets` (the function `_provision_materials`
consults to decide what must not be channelled):

```
deepslate_iron_ore    -> {deepslate_iron_ore, raw_iron}       was: {deepslate_iron_ore}
deepslate_gold_ore    -> {deepslate_gold_ore, raw_gold}       was: unguarded
deepslate_copper_ore  -> {deepslate_copper_ore, raw_copper}   was: unguarded
deepslate_diamond_ore -> {deepslate_diamond_ore, diamond}
nether_quartz_ore     -> {nether_quartz_ore, quartz}
stone  (control)      -> {stone, cobblestone}
stone + raw_iron criterion -> raw_iron NOT in gather set       (still channels: correct)
```

Note on method: my first probe called `_provision_materials` with the wrong
signature and the output was the directives unchanged — I nearly read "no
channel". Its real signature is `(bot_name, directives, criteria: str)`; the
no-channel path is the *unchanged directives* list, which is
indistinguishable from "one directive, nothing added". I fell back to asserting
on `_gather_targets`, whose output is unambiguous, and re-derived the guard from
`plan_orchestrator.py:1201` (`if material in gathered: continue`).

## Predicate vs Java: rule order reproduces the authority

Transcribed `resolveDrop` (MineBehavior.java:570-598) and fuzzed the Python
predicate against it over 7 prefixes × 28 bases, skipping only the
registry-check fallback (undecidable without a registry). For every ore, and
for `stone`/`sand`/`red_sand`/`gravel`/`dirt`/`clay`/`obsidian`/
`cobblestone`/`ancient_debris`, the two agree exactly — including the prefix
cases, and including the order trap in both directions:

- Java's `cobblestone` contains-rule precedes `stripped.equals("stone")`, so
  `cobblestone` → `cobblestone`; a "two independent rules" reading would say
  `cobblestone` → `cobblestone` by exact key, hiding the collision.
- `stone` is exact after the contains block, so `stone` → `cobblestone` but
  `stone_bricks` → itself. Both sides agree.
- `polished_deepslate` → itself (no rule matches; fallback), not cobblestone.

The commit's ordering claim is true, not just asserted.

## Finding 1 (blocking): the Java `log` rule has no mirror and no test

Java `MineBehavior.java:583` is a drop rule:

```java
if (t.contains("log")) return "minecraft:" + (t.contains(":") ? t.split(":")[1] : "oak_log");
```

The Python predicate has no `log` family rule, so a prefixed/stripped log falls
through to the exact table and then to the fallback. Effect **today** is benign —
every shipped log id drops under its own name, so guarded-id == fallback-id — and
I will not overstate it: this is not a live defect. It is a missing rule in the
one function whose stated contract is "mirrors resolveDrop", and the case where
the fallback and the rule disagree (`""`, bare `"log"` → Java `oak_log`, Python
`log`) is not a real id either.

What makes it blocking is the test, not the current output:

- The builder's message says the log return "is no longer silently excluded, it
  just is not a fixed pair". That describes the *source*, not the *test*. Run on
  the real source, the parity parser still skips it: 20 `return` lines in
  `resolveDrop`, 17 parsed, and the three skipped are the log-concatenation
  return, `return id`, and `return null`.
- The parity test generates probes only from parsed rules
  (`test_gather_not_channel.py:164-170`), so the set of things it checks is
  bounded by the parser — the same premise bug as before, one return narrower.
- **Mutant: the predicate gains no `log` rule** → mutant asserted applied →
  `test_gather_not_channel` **12 tests, OK**. Zero reds. This is the "contains
  rules removed" mutant the commit reports as 11 failures, with the log rule as
  the only thing removed.

So "every Java drop rule is reproduced" passes while one Java drop rule is not
reproduced. The test's name needs to be true.

### Required
Add a `log` case to the parity coverage that does not depend on the parser:
probe a log id the predicate currently maps by fallback — `spruce_log`,
`stripped_oak_log`, `birch_log` — through the parsed-rule model **and** the
Python predicate, comparing both to Java's modelled rule. (A pure round-trip on
log ids cannot distinguish rule from fallback; the parity test needs to compare
against a model that *has* the log rule, plus at least one assertion that a log
id resolves identically on both sides.) Confirm the new assertion reddens on the
mutant above (remove the log rule from the predicate).

## Finding 2 (blocking): `ab5ac69` carries an unrelated spec edit

`git show ab5ac69 --name-only`:

```
agent/plan_orchestrator.py
agent/test_gather_not_channel.py
openspec/changes/planner-prompt-declines/specs/l3-spec-driven-planning/spec.md
```

That spec file belongs to a different change and was not in `59f0203`
(gather-not-channel) or `4795bb6`. Its delta (+49/−2) adds
"An under-specified ask is planned, not clarified" and "A clarify must not
assert a fact the bot does not have". It may be good work — it is not mine to
judge inside this review — but it is a product-behaviour requirement landing
undeclared inside a commit labelled `fix(mine): mirror resolveDrop's contains
rule`, with no spec-first commit of its own and no review on this row.

### Required
Either split it out to its own row (with its own spec-first commit) or say here,
in one line, that this row is authorised to carry it and who reviews it. It
must not arrive under a drop-rule commit message.

## Verified

- **Suite**: `test_gather_not_channel` 12 tests OK on a clean archive.
- **Mutant "contains → exact equality"** (my own fresh copy): 10 failures — 8
  `deepslate_*` subTest lines, the parity test, and `test_nether_quartz_ore_
  names_its_drop` (previously `nether_quartz_ore` was unguarded). Consistent
  with the builder's "8 deepslate variant failures"; the count differs because I
  named the failure lines and they may have counted a subset. Each red is the
  mechanism it should be.
- **Mutant "drop the log rule"**: **survives** — Finding 1.
- **Spec**: `openspec validate gather-not-channel --strict` → "is valid", rc=0.
- **Task 4.5** is now honest (the earlier suite's coverage gap where the raw id
  was not guarded — I had flagged the deepslate family as the *unguarded* case;
  the fix flips the guard to cover both ids).

## Minor

- `plan_orchestrator.py:1111-1112` comment says "`quartz_ore` catches
  `nether_quartz_ore`". It does not — `"nether_quartz_ore"` does not contain
  `"quartz_ore"`. `nether_quartz_ore` is guarded today because the fallback
  returns the block's own id, and the test turns on that. The comment claims a
  Java rule that Java does not have (Java's contains block has `quartz_ore`,
  which the same string fails too, so Java also falls through — to the registry
  fallback). Comment only; the behaviour is right.
- Builder's reported mutant count (11) vs mine (10 for the contains-to-exact
  mutant) — theirs may include a dashboard/module-scope difference or count a
  different mutant shape. Not load-bearing; each of my reds is named above.

## Not claimed

The Java suite was not run for this rev. The diff's Java path is untouched
(`git show ab5ac69 --name-only`), so Java behaviour cannot have changed; the
Java-side statements here are read from source, and the builder's own note that
they did not re-run Gradle for this rev is accurate and acceptable.
