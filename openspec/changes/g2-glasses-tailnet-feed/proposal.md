# G2 glasses status endpoint — phase 2: tailnet exposure

## Why

The owner chose option 1 on 12-19 16:54Z: "a separate read-only feed over
Tailscale". Phase 1 shipped the glasses listener on port 5001 as a ClusterIP
Service (`aibot-glasses`) with no route from outside the cluster. The owner's
G2 glasses reach it over the tailnet, as their own tailnet device.

## What changes

| | today (live 12-19) | after |
|---|---|---|
| glasses feed from the tailnet | none — ClusterIP only | `http://aibot-glasses:5001/api/glasses/status` on the tailnet |
| tailnet device for the feed | none | one, port 5001 only |
| dashboard on the tailnet | `aibot-dashboard:5000` (prod), `aibot-dashboard-test:5000` (test) | unchanged |
| prod and test hostnames | n/a | `aibot-glasses` (prod), `aibot-glasses-test` (test) |

Only the glasses listener goes on the tailnet, as its own tailnet device. The
dashboard (:5000, unauthenticated mutating routes) is not reachable through
it: the feed's tailnet hostname fronts the `aibot-glasses` Service, whose
only port is 5001 and whose only route is `GET /api/glasses/status`.

## Source facts (read live 12-19 17:0xZ)

- Existing pattern, same namespaces: `minecraft/aibot-agent` is annotated
  `tailscale.com/expose: "true"` + `tailscale.com/hostname: aibot-dashboard`;
  `minecraft-test/aibot-agent` is `tailscale.com/expose: "true"` +
  `tailscale.com/hostname: aibot-dashboard-test`. Both keep `type: ClusterIP`
  and a single port (5000). This is the tailscale operator exposing Services
  annotated in our own namespace; no operator or ingress change.
- `aibot-glasses` (both namespaces) today: `type: ClusterIP`,
  `selector: {app: aibot-agent}`, one port `glasses` 5001 -> 5001, labels
  `app: aibot-agent`, `app.kubernetes.io/part-of: aiplayermod`, no tailscale
  annotations. It has endpoints in both namespaces (prod 10.244.2.230, test
  10.244.2.228).
- The repo manifest `deploy/agent-glasses-service.yaml` is one namespace-less
  file (deployed per namespace). Two namespaces cannot share one
  `tailscale.com/hostname` (distinct devices need distinct hostnames), so the
  manifest change carries the annotation per namespace.
- The agent Deployment's pods in both namespaces carry `app: aibot-agent`,
  so the glasses Service selector alone (`app: aibot-agent`) reaches the
  same pods as it does today; the selector is not changed.

## Out of scope

- Port 5000 / the dashboard Service / `aibot-dashboard*` hostnames: no change.
- Any change to the glasses app, its routes, its body or its timing.
- Any Ingress, NodePort or LoadBalancer Service.
