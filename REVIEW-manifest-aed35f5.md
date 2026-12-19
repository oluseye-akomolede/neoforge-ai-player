# REVIEW — manifest g2-glasses-tailnet-feed at aed35f5

Reviewed rev: `aed35f5` (parent `814839c`, the spec-PASSed rev) in detached worktree
`/tmp/rev-aed35f5`. Verdict: **PASS**.

Row: `qitem-20261219165924-aa968a061cd1e33a`.

## Scope

`814839c..aed35f5` = one commit, three files, +57/-2:

| file | change |
|---|---|
| `deploy/agent-glasses-service.prod.yaml` | new, 27 lines |
| `deploy/agent-glasses-service.test.yaml` | new, 27 lines |
| `openspec/changes/g2-glasses-tailnet-feed/tasks.md` | 5 lines: ticks 1.1 and 1.2 |

No code, no live spec, no Deployment, no port-5000 Service, no `deploy/kustomization.yaml`
changed.

## What the files say (parsed with PyYAML at the rev)

| field | prod | test | live today (both namespaces) |
|---|---|---|---|
| metadata.name | aibot-glasses | aibot-glasses | aibot-glasses |
| metadata.namespace | minecraft | minecraft-test | minecraft / minecraft-test |
| labels | `app: aibot-agent`, `app.kubernetes.io/part-of: aiplayermod` | same | same (read live 12-19) |
| annotations | `tailscale.com/expose: "true"`, `tailscale.com/hostname: aibot-glasses` | `tailscale.com/expose: "true"`, `tailscale.com/hostname: aibot-glasses-test` | `{}` |
| spec.type | ClusterIP | ClusterIP | ClusterIP |
| spec.selector | `app: aibot-agent` | `app: aibot-agent` | `app: aibot-agent` |
| spec.ports | `glasses 5001 -> 5001 TCP` | `glasses 5001 -> 5001 TCP` | `glasses 5001 -> 5001 TCP` |

The label, selector, port and type fields are byte-equal to the live
`aibot-glasses` Services (read `kubectl -n <ns> get svc aibot-glasses -o json` on
controlplane at 12-19 ~17:00Z). The only additions are `metadata.namespace` and the two
`tailscale.com/*` annotations — the per-namespace split the delta asks for.

## Checked against the requirement Glasses Feed On The Tailnet (spec PASS at 814839c)

- **Hostnames per namespace, distinct, not a dashboard hostname.** prod annotation
  `aibot-glasses`; test `aibot-glasses-test`. Neither equals the dashboard devices
  `aibot-dashboard` / `aibot-dashboard-test` (live `minecraft/aibot-agent`,
  `minecraft-test/aibot-agent`, annotation read live). Because the files carry
  `metadata.namespace`, applying one cannot rename the other.
- **Port 5001 only.** Each file has exactly one port entry, 5001 -> 5001. The live
  `aibot-glasses` has the same single port; port 5000 is only on the separate
  `aibot-agent` Service, untouched.
- **Same tailscale operator pattern.** Live shows the operator (`tailscale/operator` 1/1,
  540d) exposing annotated Services in all these namespaces; the existing exposed ones
  (`aibot-agent` both ns, `minecraft-server`, `minecraft-test-server`, palworld,
  soulmask) carry exactly `tailscale.com/expose: "true"` plus an optional
  `tailscale.com/hostname`, no other annotations. The new files match that shape.
- **Selector reaches the agent pod and nothing else.** Live pods: `app: aibot-agent`
  with `tier: prod` (minecraft, `aibot-agent-6c6b657554-ptx8m`) and `tier: test`
  (minecraft-test, `aibot-agent-test-5f959f5c7c-vxcj6`). `aibot-glasses` endpoints today
  are those pods (prod 10.244.2.230). The selector is unchanged, and the only other
  Service selecting `app: aibot-agent` is the stale `mindcraft/aibot-agent` (no pods,
  no tailscale annotation), so the selector cannot reach a non-agent pod today.
- **Routes unchanged.** `agent/dashboard/glasses.py:4-5` at the rev: one route
  `GET /api/glasses/status`, every other path 404, port 5001, no token — same as the
  live wording of Glasses Listener Isolation. Nothing in this rev changes the app.

## Validation at the rev

- `openspec validate g2-glasses-tailnet-feed --strict` — valid, rc 0.
- `openspec validate --specs --strict` — 16 passed, 0 failed.
- `openspec validate --all --strict` — 38 passed, 7 failed (45 items): the same
  pre-existing 7-change baseline as 814839c.
- Tasks: 1.1 ticked with the review ref (`REVIEW-spec-814839c.md` at `eaee372`),
  1.2 ticked. No other task box changed; 2.1-2.3 stay open (this is the review they
  wait on).

## Non-blocking notes (not defects in this rev)

1. **Kustomize path is unchanged.** `deploy/kustomization.yaml` still lists
   `agent-glasses-service.yaml` (namespace `mindcraft`); the two new files are not in
   it, and `kubectl kustomize deploy` is not the apply path the lead uses (the lead
   applies `kubectl -n <ns> apply -f deploy/agent-glasses-service.<prod|test>.yaml`,
   which the file headers state). Nothing in the repo consumes `deploy/` at build or
   test time. Leave as is unless the lead prefers the kustomize file updated.
2. **Selector stays `app: aibot-agent`, no `tier`** — as the builder said and as the
   delta text requires ("fronts the same pods as today"). The test namespace's exposed
   dashboard Service selects `app: aibot-agent, tier: test`; adding tier to
   `aibot-glasses` would need the base file split by tier too and is out of this
   change. My round-1 note stands closed on the builder's reasoning.
3. **Apply order.** The lead should apply the .prod/.test file in place of the
   ClusterIP `agent-glasses-service.yaml` in each namespace; applying both the base
   file and the exposed file in one namespace would strip the annotations again.
   Task 3.1 is the lead's verification.
