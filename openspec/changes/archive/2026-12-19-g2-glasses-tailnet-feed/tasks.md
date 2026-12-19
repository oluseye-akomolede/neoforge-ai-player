# Tasks — G2 glasses feed on the tailnet (phase 2)

Owner chose option 1 on 12-19 16:54Z: "a separate read-only feed over
Tailscale". Lead row qitem-20261219165630-221d353891167a0f: spec first, then
manifest annotation; the lead applies and verifies; the builder does not apply
manifests or touch pods.

## 1. Spec (before any manifest change)

- [x] 1.1 `g2-glasses-tailnet-feed` spec delta reviewed and PASSed
      (REVIEW-spec-814839c.md at eaee372).
- [x] 1.2 `openspec validate g2-glasses-tailnet-feed --strict` passes.

## 2. Manifest annotation (after spec PASS)

- [x] 2.1 Expose the `aibot-glasses` Service on the tailnet per namespace:
      prod `tailscale.com/expose: "true"` + `tailscale.com/hostname:
      aibot-glasses`; test `tailscale.com/expose: "true"` +
      `tailscale.com/hostname: aibot-glasses-test`. Ports/selector unchanged
      (5001 only).
- [x] 2.2 Hostnames carried per namespace so applying one cannot rename the
      other.
- [x] 2.3 Manifest reviewed and PASSed; reviewed sha sent to the lead
      (REVIEW-manifest-aed35f5.md at 1d85fd4; sent 12-19 17:02Z).

## 3. Lead applies and verifies (not the builder)

- [x] 3.1 Lead applies; `http://aibot-glasses:5001/api/glasses/status` and
      `http://aibot-glasses-test:5001/api/glasses/status` answer from the
      tailnet; any other path is 404; the device exposes only 5001.
- [x] 3.2 Archive this change when it ships to production (after the owner
      OKs; not before).
