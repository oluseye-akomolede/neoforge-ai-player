# REVIEW — spec review: g2-glasses-tailnet-feed at 814839c

Verdict: **PASS** (spec delta only; the manifest change is a separate row).
Row: qitem-20261219165758-d400b73c263ee536.
Reviewed at detached worktree `/tmp/rev-814839c` (HEAD 814839c, parent 24aebc8).

## What the rev is

`git show --stat 814839c`: three new files under `openspec/changes/g2-glasses-tailnet-feed/`
only — `proposal.md` (49 lines), `tasks.md` (30), `specs/dashboard/spec.md` (47).
No code, no manifest, no live spec changed.

- Validation at 814839c: `openspec validate g2-glasses-tailnet-feed --strict` =
  "Change 'g2-glasses-tailnet-feed' is valid" rc 0.
  `--all --strict` 38 passed / 7 failed (45 items) — the same 7 baseline changes as at
  24aebc8 plus the one new change. `--specs --strict` 16/0.

## Delta content

One ADDED requirement, `Glasses Feed On The Tailnet` (delta spec lines 3-47), 4 scenarios:
feed answers over the tailnet; any other path 404; dashboard not reachable through this
device; prod and test use distinct tailnet hostnames.

Requirements checked against the tree and the live cluster (read 12-19 ~17:0xZ on
controlplane; this seat has no local kubectl):

| Claim | Check |
|---|---|
| `aibot-glasses` exists in both namespaces, ClusterIP, selector `{app: aibot-agent}`, one port 5001 -> 5001, no tailscale annotations | live `minecraft/aibot-glasses` and `minecraft-test/aibot-glasses`: ClusterIP, selector `{"app":"aibot-agent"}`, ports `[{"name":"glasses","port":5001,"targetPort":5001}]`, annotations only `kubectl.kubernetes.io/last-applied-configuration`. Matches. |
| dashboard device carries `tailscale.com/expose: "true"` + `tailscale.com/hostname` | live `minecraft/aibot-agent` `{expose: true, hostname: aibot-dashboard}`, `minecraft-test/aibot-agent` `{expose: true, hostname: aibot-dashboard-test}`; both ClusterIP, port 5000, `tailscale.com/finalizer` present. Matches. |
| endpoints exist in both namespaces | live endpoints 10.244.2.230 (prod) and 10.244.2.228 (test); pod in prod is `aibot-agent-6c6b657554-ptx8m` on 10.244.2.230. Matches. |
| pods carry `app: aibot-agent` in both namespaces | prod pod labels `app=aibot-agent,pod-template-hash=…,tier=prod`; test deployment `aibot-agent-test` labels `{"app":"aibot-agent","tier":"test"}`. Matches. |
| port 5000 is not on the glasses Service, dashboard device unchanged | glasses Service ports list is a single 5001; nothing in the delta changes `aibot-agent`. |
| repo manifest today is one namespace-less file `deploy/agent-glasses-service.yaml` listed in `deploy/kustomization.yaml` (namespace: mindcraft) | confirmed in the rev: both files, kustomization `resources:` lists `agent-glasses-service.yaml`, single `namespace: mindcraft`. |
| hostnames distinct prod vs test, not a dashboard hostname | `aibot-glasses` / `aibot-glasses-test` vs `aibot-dashboard` / `aibot-dashboard-test` — distinct. |

The exposure mechanism claimed ("tailscale operator exposing Services annotated in our own
namespace") matches what is live: both dashboard Services carry the operator's finalizer
and the annotations are in the live metadata, so the pattern the delta names is the one in
use.

The "glasses app, routes, body and timing unchanged" paragraph and its scenario reference
the live `Glasses Listener Isolation` requirement (live spec lines 170-185: second FastAPI
app on port 5001, only `GET /api/glasses/status`, every other path 404, no token), which
exists at the rev. The 404 scenario for `/api/command` follows that requirement's "every
other path MUST be 404".

## Non-blocking notes

1. **Selector breadth on the exposed Service.** In `minecraft-test` the exposed
   `aibot-agent` Service selects `{app: aibot-agent, tier: test}` while `aibot-glasses`
   selects only `{app: aibot-agent}`. Live, the only other Service in any namespace that
   selects `app: aibot-agent` is `mindcraft/aibot-agent` (stale, no pods, no tailscale
   annotations). Making the glasses device expose only the agent pod, not anything else
   that later gets the `app: aibot-agent` label, would mean adding `tier` to the
   `aibot-glasses` selector. The proposal explicitly leaves the selector unchanged and the
   delta says "selector not changed", so this is not a blocker for this delta; worth a
   thought when the manifest is edited (same-pods-today claim in the proposal is correct).
2. **"Carried per namespace in the manifest".** `deploy/` at the rev holds one
   `agent-glasses-service.yaml` under a kustomization with a single `namespace: mindcraft`;
   the live Services were applied with `aibot-dashboard` / `aibot-dashboard-test` carried
   per namespace (visible in each Service's `last-applied-configuration`), but that
   per-namespace split does not live in `deploy/` for the dashboard Service either. The
   requirement is on the outcome ("applying one namespace's manifest cannot rename the
   other's device"); task 2.2 is where the manifest design has to make that true. Not a
   delta defect.

## Conclusion

PASS for the spec delta at 814839c. Manifest annotation (task 2.1/2.2) is the next row and
gets its own review against this requirement.
