# Run plan — O-1 5.6 live probe: a failed block/entity search reports the failure

Queue: `qitem-20261127115611-3664c8e4` (built, PASS at `6c5c9fe`) · gated by `qitem-20261127121219-9c93da812dbcdc64`
Scope: **minecraft-test only.** Prod is not touched. No archive until 5.6 passes (5.5).

## What 5.6 must show

Both verbs, on a live test server: a search whose mod call **throws** reaches the script
as `look.queries.<name> == {ok: false, reason: "error"}` with the mod's text — for a
`blocks` query AND an `entities` query. Command + output go in the deploy notes.

## Which half produces what (read from source, not inferred)

| fact | where | half |
|---|---|---|
| mod sends `error` on a thrown search | `HttpApiServer.java` `searchAnswer` (this change) | mod jar |
| `reason:"error"` set from the mod's `error` key | `agent/script_tick.py:663` (`_normalise_query_result`) | agent image |
| `message` mirrors `error` | `agent/script_tick.py` setdefault (this change, reviewer ruling A) | agent image |

So **both halves must be on the test server**: the mod to emit `error`, the agent to map it
to `reason:"error"`. A test that deploys only the mod proves the wire but not the agent mapping;
only the agent proves the mapping but has no error to map. 5.6 needs both.

## Moving part 1 — mod jar (from the landed rev, not the branch)

Precondition: the lead lands `6c5c9fe`. The jar is built from that rev so the deployed bytes are
the reviewed bytes. Build on this VM, bounded (JVM: no `ulimit -v`):

```
nice -n 19 ./gradlew build -x test --max-workers=2 -Xmx2g   # org.gradle.jvmargs=-Xmx2g
```

Upload and verify **by content**, per deployment spec:

```
mc cp ~/neoforge-ai-player/build/libs/aiplayermod-1.0.0.jar \
      minio/minecraft-mods/test/current/aiplayermod-1.0.0.jar
mc cat minio/minecraft-mods/test/current/aiplayermod-1.0.0.jar | md5sum
md5sum ~/neoforge-ai-player/build/libs/aiplayermod-1.0.0.jar      # must match
mc stat minio/minecraft-mods/test/current/aiplayermod-1.0.0.jar   # confirms target, not exit code
```

Two traps the deployment spec names, honoured here:
- **Not** the ETag: a multipart upload returns `<md5>-<parts>`, not the file md5. Compare content md5.
- `mc cp` to a wrong path can silently no-op and exit 0. Confirm with `mc stat`, not `$?`.

Keep the current jar for rollback: `cp /mods/aiplayermod-1.0.0.jar /data/rollback-aiplayer-<label>.jar`
from inside the pod BEFORE restart (the mod-sync init container clears `/mods` on restart, so a
copy inside `/mods` is not a backup — copy into `/data`, a different PVC).

## Moving part 2 — agent image

```
docker build -t harbor.arcadia-ecs.local/aiplayermod/agent:o1-6c5c9fe agent/
docker push  harbor.arcadia-ecs.local/aiplayermod/agent:o1-6c5c9fe
```

(`DOCKER_CONFIG=~/.docker-minecraft`, `nice -n 19`.) Record the **registry manifest digest**,
not a local image id.

Deploy by digest, as prod does:
```
kubectl -n minecraft-test set image deployment/aibot-agent-test \
  agent=harbor.arcadia-ecs.local/aiplayermod/agent@sha256:<digest>
```

## Moving part 3 — restart the server so mod-sync re-pulls

**What a restart touches, and what it does not** (measured from the live deployments, 2026-11-27):

| deployment on minecraft-test | affected by the server restart? |
|---|---|
| `minecraft-test-server` | YES — recreated; world reload; ~1-3 min to `/health` ok |
| `aibot-agent-test` | NO for the server restart; needs its OWN `set image` rollout if the agent image changes |
| `agent-script-runner` | NO |
| `hive-service`, `l2-mcp`, `llm-gateway` | NO — separate deployments |
| `ollama-*`, `pgvector` | NO |

Disruption: anyone playing on minecraft-test right now is disconnected while the pod recreates.
No data loss — the preStop hook saves the world via RCON before the pod goes. This is a
disruption, not a data risk, but it is real and belongs in the plan rather than discovered live.

**Who is on minecraft-test now** (measured 2026-11-27 ~12:15Z from the server log, not assumed):
- **5 occupants, all our own bots: Scout, Tiller, Mystic, Axiom, Forge. Zero humans.**
- Every `logged in` event maps to an `aiplayermod ... Spawned bot: <name>` line — they are
  mod-spawned bots, not players. They already cycle every ~3 min (Despawned all 5 at 11:49:28,
  re-spawned by 11:49:53), so a restart is a reconnect they perform routinely.
- No `joined the game` (human) events in the window. Human cost of the restart: **none observed.**
- This is a log-derived count, not a live `list` over RCON (which needs the credential). It is
  authoritative for names because each login is paired with a mod spawn line.

Never delete the pod. Per deployment spec:
```
kubectl -n minecraft-test rollout restart deployment/minecraft-test-server
kubectl -n minecraft-test rollout status deployment/minecraft-test-server --timeout=15m
kubectl -n minecraft-test logs deployment/minecraft-test-server -n minecraft-test -c mod-sync  # jar count
curl -s http://...:3100/health   # {"status":"ok",...}
```

## Moving part 4 — the probe, and an honest problem with it

**The provider cannot be made to throw on demand from request data.** Measured, not assumed:

- `findBlocks(String blockName, int radius, int maxCount)` (`BotPlayer.java:1286`) is total:
  an unknown id never matches (`name.contains(search)`), a huge radius is a long loop, not a
  throw. There is no `throw` in it, and none in `findEntities` (`:1313`).
- `block` reaches it via `body.get("block").getAsString()` — malformed JSON is a 400 before the
  handler, not an exception inside it (`HttpApiServer.java:1141`).
- `bot` is null-guarded with a 404 BEFORE the switch (`:376-380`), so a null bot cannot get
  into the try either.
- The whole switch sits in an outer `try` (`:381`); an exception there is a 500 from a
  *different* catch, not `searchAnswer`'s — so it would not exercise this change at all.

So a script alone can only produce `reason:"timeout"`, which the reviewer has already said
proves nothing about the error path. Reporting a green timeout as the check would be false.

### Two honest ways to witness the wiring, pick one

**Option X — fault injection (recommended).** Build a throwaway test-only jar from the landed rev
with ONE extra line at the top of `findBlocks` and `findEntities`:
`if (System.getenv("AIPLAYER_FAULT_SEARCH") != null) throw new IllegalStateException("injected");`
plus an env var set on the test server only. Deploy that jar to minecraft-test, run the probe,
record `look.queries.<name> == {ok:false, reason:"error", message:"injected"}`, then **immediately
redeploy the clean landed jar** (the injection is never merged, never promoted, never on main).
This genuinely exercises catch -> `searchAnswer` -> wire for both verbs — the exact seam JUnit
cannot see. Cost: one extra test build + one extra restart. Risk: a test-only jar briefly live;
named in the row, reverted the same session, env var unset so even a missed jar is inert.

**Option Y — a second JUnit seam at the handler.** Extract the two-line plumbing
(`searchAnswer("blocks", boundedJoin(f), f.get())`) into a method that takes the future + failure
and returns the wire map, then unit-test *that* with a completed-exceptionally future. Proves the
glue without the server, but it is more code churn and still one indirection shy of the wire.

**Option Z — accept the limit.** Ship on the diff read + the reviewer's eye (already given), mark
5.6 "not reachable without fault injection", and let the live probe be a prod smoke test later.
Cheapest; weakest evidence for exactly the seam the reviewer calls decisive.

**Pass criteria on the CLEAN jar** (the only jar that ships): for both verbs, a real search
returns its natural answer — `{ok:true, matches:[...]}` for hits, `{ok:true, matches:[]}` for a
genuine empty, and a timeout that is NOT made to throw stays `reason:"timeout"`. Record each verb's
answer verbatim. The error path (`reason:"error"` from a throwing provider) CANNOT be produced by a
clean jar — the provider methods are total (moving part 4 above). So the honest verdict is:

> Success, empty and timeout verified live; error path not exercised, covered by unit tests on
> `searchAnswer` only.

**If the recorded answers are success, empty and timeout, that IS the expected result — not a
failed probe.** No clean jar can produce `reason:"error"`, so a run that shows exactly those three
is a correct run. Do not retry it or read it as a red; retrying cannot change it.

Write exactly that. Do NOT write "probe passed". A green probe does not cover the error path, and
X (fault injection) was rejected by the lead as leaving a remote-triggerable throw in production
methods; Y (JUnit seam) was proved a no-op because `BotPlayer`'s constructor is private (`:77`) and
`player` is `private final` (`:55`), so no test can build the object `handleBotAction` calls into.

## Rollback

- mod: `mc cp` the saved `/data/rollback-*.jar` back to `test/current/`, `kubectl rollout restart`
  the server; or promote is NOT involved (test only).
- agent: `kubectl -n minecraft-test set image deployment/aibot-agent-test agent=@sha256:4a8c28da...`
  (the digest it runs today — captured above before the change).
- Verify rollback: `/health` ok, and a normal (non-throwing) `find_blocks` still returns `blocks`.

## Not in this plan
- Prod promotion (`mc-mods.sh promote`) — separate, after test validates.
- Archive (5.5) — after 5.6 passes and the change lands.
