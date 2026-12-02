# Review: c8adbb9..e7c36b9 (L3 usage logging + off-by-default frontier arm)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `c8adbb9..e7c36b9` (2 commits) on `minecraft-wt-deepseek`
Method: clean `git archive` of both revs into separate dirs; every claim driven.

## Verdict: CHANGES NEEDED

Two must-fix. Every claim the builder flagged for scepticism **holds**: the arm
is genuinely off by default (byte-identical POSTs, driven), the partition is
exact (AST test bites), and usage is logged before rejection (mutant bites).
The must-fixes are about what the arm is *steered by* and what its *presence*
removed — not about the switch logic itself.

---

## What I verified holds (the sceptical asks)

### (a) "Off by default is byte-identical" — CONFIRMED, driven

I recorded every POST `call_plan`/`call_exec`/`call_replan` emit at both revs
(`requests.post` patched, `script_mode` stubbed off, default env with the three
frontier vars unset) and compared the full sink:

- 3 POSTs each (PLAN, EXEC, REPLAN), all to `http://localhost:11434/api/chat`.
- The emitted `url`, `json` body, `headers` (None) and `timeout` are
  **byte-identical** between `c8adbb9` and `e7c36b9`. `json.dumps ... cmp` →
  identical.
- Half-configured pods (`MODEL` only, `URL` only, both empty) all fall through
  to the Ollama URL; `frontier_enabled()` is False. Fail-safe.
- The only new output is the usage line (see below); it starts `"[%s] L3 %s
  usage"`, so a local trial's existing log stream is unchanged.

The fallthrough is a pure `return requests.post(f"{OLLAMA_URL}{suffix}",
json=payload, ...)` on an untouched payload — not the builder's claim, the
bytes.

### (b) Only PLAN/EXEC/REPLAN reach the frontier — CONFIRMED

Six other `requests.post` sites in `l3_planner.py` stay hard-wired to Ollama.
Mutant: routing `partition_fleet` through `l3_post` reddens
`test_non_planner_calls_stay_local_even_when_frontier_is_on`. The partition is
real, not asserted.

### (c) Usage logged before rejection — CONFIRMED, driven

Full run of the three planner calls on the new rev logs three lines
(`PLAN`/`EXEC`/`REPLAN usage — model=… arm=local prompt_eval_count=… eval_count=…`);
the base rev logs none. An empty `finish_reason=length` frontier reply maps to
`done_reason=length` and raises the real `TruncatedAnswer` — same failure a
local truncation gives, no crash. Mutant (drop the pre-parse `log_usage`)
reddens `test_usage_is_logged_before_the_reply_is_rejected`.

The 8 new tests pass on a clean archive. Mutants I drove: (1) pre-parse
`log_usage` removed → 1 red; (2) `if True` frontier default → 1 red; (3)
`partition_fleet` via `l3_post` → 1 red. Matches the builder's claim.

### Frontier translation, as a proposal

Translated body is clean: Ollama-only keys (`options`, `format`, and the `think`
token) are not forwarded, `temperature`/`max_tokens`/`response_format` are set,
the key travels only in the `Authorization` header and never appears in the body
(checked). An OpenAI-shaped reply parses into a real plan through the existing
parser.

---

## N-1 (must-fix, NEW): a local trial that sets only `AIBOT_LLM_THINK` does not get `think`

`call_plan`/`call_exec`/`call_replan` used to splat `**think_field()` into the
POST body. Now they build the payload **without** it and hand it to `l3_post`,
whose local branch forwards `payload` verbatim. The frontier branch never
carries `think` either — it whitelists `model/messages/stream/temperature/
max_tokens/response_format` only.

`LLM_THINK` defaults to `"false"` (`config.py:180`), so with the default pod
env the wire is identical and the fix would be invisible. But:

- **Local trial, `AIBOT_LLM_THINK=true`:** the flag is read and ignored — the
  body has no `think`, the server defaults it off. Before this commit the same
  env produced `think: true`. A silent behaviour change off the default path.
- **Frontier trial:** a pod that sets the frontier vars cannot set `think` at
  all. The local-vs-frontier harness difference grows by one more variable.

Fix: add `think` to the frontier body (`payload.get("think")` or the module
`LLM_THINK`), and have the local arm take it from the payload as it does now.
Depends on the gateway carrying it (N-3) for a local run that fronts the
gateway.

## N-2 (must-fix, NEW): `l3_post` is a hand-built `/api/chat` body site, and the guard says so

`test_llm_think.GuardReachTests.test_every_chat_site_is_counted` asserts the
census of agent `/api/chat` POST sites is at least 12. `l3_post`'s local branch
(`requests.post(f"{OLLAMA_URL}{url_suffix}", json=payload, …)`) does not mention
`think_field`, so it is not counted. Driven:

- Base rev, `test_llm_think` → **OK** (6/6 original, then 15/15 at the new
  rev's test file).
- New rev, same file → **FAILS**: `10 not greater than or equal to 12`.
- Isolated on the new rev, the whole suite has **one more failure than base**:
  1122 run / 33 failures (+8 tests, +1 failure) vs base 1114 / 32.

The builder's baseline report said "same 32 failures" — the new rev is 33. The
guard is doing its job (it catches exactly the "new hand-built body site" it was
written for). The fix is to keep `l3_post`'s local branch counting as a chat
site: splat `**think_field()` into its body, or add the site to `chat_sites()`'s
census. Nothing is wrong with the arm's logic — but a guard red on the commit
is a gate failure, not a known-pre-existing one.

Companion point: the same refactor **removed think-field protection** from the
three payload sites. `test_every_chat_site_body_includes_think` only inspects
`requests.post(... json={...})` sites. With the payload now dangling, a future
`call_exec` without `think_field` would not be caught by that test (it would be
caught only by the census drop). Drive it and the census is the only net.

## N-3 (advisory, NEW): the spec's gateway requirement is not the code's design

The Requirement at `spec.md:89` ("Model Arms Differ Only by Model") says model
calls for a frontier arm MUST go **through the llm-gateway**, which routes a
provider-prefixed tag and returns the same Ollama envelope, preserving
`prompt_eval_count` and `think`. The code does the opposite: `l3_post` is a
direct second wire to `L3_FRONTIER_URL`, and the gateway's Ollama shim
(`llm-gateway app/main.py:393-450`) returns **no `prompt_eval_count`** and
does not accept `think`. So as written, the spec describes a path the commit does not
take, and the shipped gateway could not satisfy it.

This is a design question for the lead (gateway vs direct), not something to
fix blind — flag it so the spec and the code agree before the frontier run is
costed. If the answer is "direct", the requirement needs a delta; if "gateway",
the gateway needs the two fields and the arm needs to point at it.

Also from the same requirement: "every trial report records the model id each
arm actually served". The usage line carries the model, but the *report* (as
distinct from the log) does not record `L3_FRONTIER_MODEL` for a frontier
trial. Confirm the report closes this before the frontier run — otherwise the
"one variable" claim is only reconstructable from pod env.

---

## Gates

- 8 new tests: OK on a clean archive of `e7c36b9`.
- `openspec validate bot-task-evals --strict`: valid (`openspec` in the rev's
  tree).
- Full agent suite, clean archives, `discover('.', 'test_*.py')`:
  - `c8adbb9`: 1114 run, 32 failures, 2 errors, 1 skipped.
  - `e7c36b9`: 1122 run, 33 failures, 2 errors, 1 skipped. **+1**, and it is
    `test_every_chat_site_is_counted` (N-2). The +8 tests are the new file; no
    test was lost.
- Range touches `agent/l3_planner.py`, `agent/test_l3_frontier_arm.py`,
  `openspec/` only. No image code rebuilt; 5x stays on `13f02e2e` as stated.

---

## Verdict

Not ready. N-1 and N-2 are small and local (`l3_post` body / census); N-3 needs
a design answer before the frontier run is costed. Everything the builder asked
me to be sceptical about checked out — the arm genuinely is off by default and
genuinely swaps one call path — but an existing guard is red and a non-default
env path silently changed.
