## ADDED Requirements

### Requirement: Glasses Feed On The Tailnet

The glasses listener MUST be reachable from the tailnet at
`http://aibot-glasses:5001/api/glasses/status` (prod) and
`http://aibot-glasses-test:5001/api/glasses/status` (test), each as its own
tailnet device, through the `aibot-glasses` Service carrying the
`tailscale.com/expose: "true"` and `tailscale.com/hostname` annotations used
by the other exposed Services in these namespaces.

That tailnet device MUST expose **only port 5001** of the glasses listener:
the Service fronts only port 5001 (no port 5000), so the dashboard is not
reachable through this device. The dashboard's own tailnet device (port 5000)
is unchanged.

The tailnet hostnames MUST differ between prod and test
(`aibot-glasses` for prod, `aibot-glasses-test` for test) and MUST NOT be the
dashboard's hostnames (`aibot-dashboard`, `aibot-dashboard-test`). The
hostname annotation MUST be carried per namespace in the manifest so that
applying one namespace's manifest cannot rename the other's device.

The glasses app, its routes, its body and its timing are not changed by this
exposure: the feed keeps serving only `GET /api/glasses/status` and returns
404 for every other path, including every dashboard route. The feed carries
no token (see "Glasses Listener Isolation").

#### Scenario: The feed answers over the tailnet
- **WHEN** `GET http://aibot-glasses:5001/api/glasses/status` (prod) or
  `GET http://aibot-glasses-test:5001/api/glasses/status` (test) is requested
  from the tailnet
- **THEN** the answer is the glasses status body (200), as from the
  ClusterIP Service

#### Scenario: Any other path on the feed's device is not found
- **WHEN** `GET /api/command`, `POST /api/command` or any other non-glasses
  path is requested on port 5001 of the feed's tailnet device
- **THEN** the answer is 404

#### Scenario: The dashboard is not reachable through this device
- **WHEN** the exposed Service is inspected
- **THEN** its only port is 5001 and port 5000 is not exposed on it

#### Scenario: Prod and test use distinct tailnet hostnames
- **WHEN** the prod and test `aibot-glasses` Services are inspected
- **THEN** their `tailscale.com/hostname` annotations are `aibot-glasses` and
  `aibot-glasses-test`, neither of which is a dashboard hostname
