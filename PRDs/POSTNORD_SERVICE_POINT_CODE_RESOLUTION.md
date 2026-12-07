# PostNord service point code resolution at booking

| Field | Value |
|-------|-------|
| Project | karrio-postnord |
| Version | 1.0 |
| Date | 2026-11-20 |
| Status | Planning |
| Owner | PrimePack AB |
| Type | Enhancement |
| Sibling PRD | [karrio-dhl-freight-sweden PRDs/DHL_FREIGHT_SWEDEN_SERVICE_POINT_CODE_RESOLUTION.md](https://github.com/PrimePack-AB/karrio-dhl-freight-sweden) |

## Executive summary

A caller booking a MyPack Collect shipment can pass a single new shipment option, `postnord_service_point_code`, carrying a PostNord service point id.
The connector implicitly calls the Service Points v5 nearest lookup anchored on the recipient address, matches the code against the returned points, and synthesizes the six existing explicit service point options so the booking proceeds exactly as today.
If the code is absent from the nearest window, or a related precondition fails, the booking fails with a karrio `Message` before anything reaches PostNord.

Key decisions, ruled by the product owner on 2026-11-20:

- The resolution is connector-internal and lives in the proxy; no karrio core, server, serializer, or dashboard change.
- The membership window is the ten nearest points, `context=optionalservicepoint`, with type ids covering optional service points and parcel boxes.
- The implicit path is gated to service 19 (MyPack Collect).
- The new option conflicts with the six explicit detail options: both present is a hard build-time error.
- Failures surface as synthesized faults through the shared error parser, following the `entry_code` precedent.

## Open questions and decisions

All design rulings are recorded in the executive summary; none block implementation.

Two items are scheduled inside the plan rather than decided here:

| Item | Disposition |
|------|-------------|
| Sandbox probe for a code-resolved booking | Implementation phase 5; the servicepoints GET is budget-free, the booking itself consumes budget |
| Upstream unified `options.service_point_code` | Out of scope; karrio core has no unified service point contract (verified against the fork and upstream main on 2026-11-20), so any upstream proposal is a separable capability-contract PR |

Non-goals:

- No dashboard UI work (standing decision 2026-09-11).
- No coordinate-anchored lookup; the booking payload carries an address, so `nearest/byaddress` is the only anchor.
- No change to the semantics of the six explicit options.
- No new connection config; the feature is opt-in per shipment through the option itself.

## Problem statement

Current state:

- Booking to a chosen service point requires six explicit options: `postnord_service_point_id` plus `postnord_service_point_name/_street/_city/_postal_code/_country_code` (`karrio/providers/postnord/units.py:248-257`).
- `_service_point_details` raises a field error when the id arrives without all five detail values (`karrio/providers/postnord/shipment/create.py:1423-1456`), so a caller holding only a point id cannot book.
- The caller must run the Service Points lookup out of band, through `gateway.proxy.find_service_points` or external tooling, then copy the details into options.
- Nothing validates that the chosen point is near the recipient or applicable to the product; PostNord routes from the delivery party details, so a wrong choice misroutes rather than fails.
- No connector in the karrio ecosystem performs an implicit lookup at booking time; every booking-to-a-code precedent passes the code through blind.

Desired state:

- `options.postnord_service_point_code` alone books to a chosen point.
- The connector resolves the code to full details through the nearest lookup, validates membership in the ten-nearest window under the checkout-recommended filter set, and reuses the existing delivery party construction unchanged.
- A code outside the window, a service other than 19, or a conflicting explicit option fails the booking with a stable fault code and no request to PostNord.

## Goals and success criteria

| Goal | Success criterion |
|------|-------------------|
| One-call code booking | A shipment create with only `postnord_service_point_code` produces the same wire request as the six-option form, including `deliveryParty` with `partyIdType` 156 and the auto-appended A7 addon |
| Applicability validation | A code absent from the ten-nearest window yields a `Message` with fault code `SERVICE_POINT_CODE_NOT_FOUND` and no booking request leaves the proxy |
| Deterministic conflicts | Code plus any explicit detail option yields a build-time field error naming both keys |
| Service gate | The code option on a service other than 19 yields a build-time field error naming the option and the allowed service |
| Zero core impact | No change outside this repository; the option reaches the connector verbatim through the free-form options dict (`modules/core/karrio/server/core/gateway.py:293-299` in the karrio fork) |
| Regression safety | Full offline suite passes; existing six-option and no-option behaviors unchanged |

## Alternatives considered

| Alternative | Pros | Cons | Decision |
|-------------|------|------|----------|
| Karrio core generic pre-booking step | Uniform across carriers | Fork change to upstream core; no unified contract exists to hook into; blast radius | Rejected |
| Client or SDK two-call orchestration | No connector change | Contradicts the implicit-resolution requirement; every client re-implements match and failure handling | Rejected |
| Status quo external driver | Already documented and working | Pushes correctness onto callers; no applicability guard; two round trips per booking | Rejected |
| Connector-internal proxy resolution | No upstream dependency; reuses lookup and party construction; single guard point | Booking latency grows by one GET when the option is present | Chosen |

## Technical design

### Option

| Aspect | Value |
|--------|-------|
| Name | `postnord_service_point_code` |
| Enum member | `ShippingOption.postnord_service_point_code = lib.OptionEnum("servicepointCode", str)` in `units.py` |
| Wire | Never sent to PostNord; the wire code is inert and joins the `additional_service_codes` exclusion set alongside `SERVICE_POINT_DETAIL_OPTIONS` |
| Value | A PostNord `servicePointId` string, whitespace-stripped before comparison |

### Resolution flow

```
                options.postnord_service_point_code
                              │
                              ▼
              ┌───────────────────────────────┐
              │ shipment_request (pure build) │
              │  conflict check vs 6 options  │──error──> FieldError (both keys)
              │  service gate: basicService   │──error──> FieldError (19 only)
              │  stash resolution spec in ctx │
              └──────────────┬────────────────┘
                             ▼
              ┌───────────────────────────────┐
              │ proxy.create_shipment         │
              │  ctx carries resolution spec? │
              └──────┬───────────────┬────────┘
                no   │               │ yes
                     │               ▼
                     │   ┌────────────────────────────┐
                     │   │ GET /rest/businesslocation │
                     │   │ /v5/servicepoints/nearest/ │
                     │   │ byaddress                  │
                     │   │  countryCode   = recipient │
                     │   │  postalCode+city+street    │
                     │   │  numberOfServicePoints=10  │
                     │   │  context=optionalservice-  │
                     │   │          point             │
                     │   │  typeId=<applicable set>   │
                     │   └─────────────┬──────────────┘
                     │                 ▼
                     │   ┌────────────────────────────┐
                     │   │ match code against each    │
                     │   │ point id (servicePointId)  │
                     │   └──────┬─────────────┬──────┘
                     │      hit │          miss │
                     │          ▼               ▼
                     │  ┌──────────────┐  ┌────────────────────┐
                     │  │ synthesize 6 │  │ synthesized        │
                     │  │ detail opts  │  │ compositeFault:    │
                     │  │ rebuild pure │  │ SERVICE_POINT_CODE │
                     │  │ request      │  │ _NOT_FOUND + ids   │
                     │  └──────┬───────┘  └─────────┬──────────┘
                     ▼         ▼                    ▼
              ┌─────────────────────────────────────────┐
              │ error parser -> (messages, shipment)    │
              └─────────────────────────────────────────┘
```

### Lookup parameters

| Parameter | Value | Source |
|-----------|-------|--------|
| `countryCode` | Recipient country code | `recipient.address.country_code` |
| `postalCode` | Recipient postal code | `recipient.address.postal_code` |
| `city` | Recipient city | `recipient.address.city` |
| `streetName`, `streetNumber` | Present when the recipient address carries them | `recipient.address` |
| `numberOfServicePoints` | `10` | Ruling: ten-nearest window |
| `context` | `optionalservicepoint` | Spec-recommended value for checkout and TA systems |
| `typeId` | `4,6,24,25,37,38,44,46,54,61,2` | Optional service points plus parcel boxes; excludes collect-in-store (51) and early collect (73) |

### Matching

The target is `str(code).strip()` compared against each normalized point's `id` (the `servicePointId`).
PostNord `servicePointId` values are unique within a country, so no ambiguity rule is needed; the first match wins and comparison is exact after stripping.

### Synthesis and rebuild

On a hit, the proxy drops `postnord_service_point_code` from the payload options and injects the six explicit options mapped from the matched point:

| Explicit option | Matched point source |
|-----------------|----------------------|
| `postnord_service_point_id` | `id` (`servicePointId`) |
| `postnord_service_point_name` | `name` |
| `postnord_service_point_street` | `address.streetName` plus `streetNumber` when present |
| `postnord_service_point_city` | `address.city` |
| `postnord_service_point_postal_code` | `address.postalCode` |
| `postnord_service_point_country_code` | `address.countryCode` |

The delivery address is used, not the visiting address, because it is the EDI and label address per the normalization comment in `service_points.py`.
The proxy then re-invokes `create_shipment_request` on the enriched payload; because the builder is pure, the rebuilt request is byte-identical to the six-option form, and the A7 auto-append and `deliveryParty` construction flow through the existing code unchanged.

### Failure taxonomy

| Failure | When | Shape |
|---------|------|-------|
| Conflict with explicit options | Build time | `FieldError` naming `postnord_service_point_code` and the offending explicit keys; `SHIPPING_SDK_FIELD_ERROR` message; no lookup, no booking |
| Service other than 19 | Build time | `FieldError` naming the option and service 19; no lookup, no booking |
| Lookup transport or auth failure (for example 403 on an unauthorized key) | Proxy, after the GET | Carrier `Message` through the existing service points error path |
| Code not in window, or empty result | Proxy, after the GET | Synthesized `compositeFault` response with fault code `SERVICE_POINT_CODE_NOT_FOUND`; the message lists the candidate ids from the window; parsed to a `Message`, no booking |
| Matched point missing an address member | Proxy, after the GET | Treated as not-found; same synthesized fault |

The synthesized-fault mechanism follows the `entry_code` length-check precedent (`karrio/mappers/postnord/proxy.py:121-139`): a build-time rejection must not reach PostNord, so the proxy fabricates a composite fault and lets the shared error parser produce the `Message`.

Points outside the ten-nearest window are reachable through the six explicit options; that is the documented escape hatch for deliberate far-point choices.

## Edge cases and failure modes

| Case | Handling |
|------|----------|
| Code option arrives via rate meta merge rather than caller options | The connector sees the merged dict; the option behaves identically regardless of origin |
| Code with surrounding whitespace | Stripped before comparison |
| Recipient address lacks street | `byaddress` requires postal code or city; street is optional in the spec, so the lookup still runs |
| Lookup returns points whose `deliveryAddress` differs from `visitingAddress` | Synthesis uses `deliveryAddress` deliberately; the label and EDI need it |
| Existing callers passing the six options | Unchanged path; the code option is simply absent |
| Caller passes both the code and the same id in the explicit family | Still a conflict error; no value-equality exemption |
| `service` given as a karrio service name rather than the code 19 | The gate resolves through `ShippingService.map(...).value_or_key` as the rest of create does |

## Implementation plan

| Phase | Files | Content | Effort |
|-------|-------|---------|--------|
| 1 | `karrio/providers/postnord/units.py` | Option enum member; exclusion from `additional_service_codes` (extend the `SERVICE_POINT_DETAIL_OPTIONS` mechanism or a parallel set); constants for the typeId set, context, window size, and gate service `"19"` | S |
| 2 | `karrio/providers/postnord/shipment/create.py` | Read the option from typed options; conflict check against the six; service gate; stash `{code, address fields}` in `Serializable.ctx` when resolution is needed | M |
| 3 | `karrio/providers/postnord/service_points.py` | A resolution helper building the booking-time nearest query from a recipient address and matching a code against parsed points | S |
| 4 | `karrio/mappers/postnord/proxy.py` | In `create_shipment`: detect the ctx spec, run the lookup, on hit synthesize the six options and rebuild through `create_shipment_request`, on miss synthesize the `SERVICE_POINT_CODE_NOT_FOUND` composite fault | M |
| 5 | `tests/postnord/test_service_point_code_booking.py` | New module per the testing strategy | M |
| 6 | `sandbox_tests/postnord/` | One deliberate probe: code-resolved booking of a 19 shipment; the nearest GET is budget-free | S |
| 7 | `README.md`, `docs/` | Options reference entry, booking docs section, working note linking evidence | S |

No generated files are touched: `mapper.py`, `karrio/schemas/postnord/*`, and `schemas/*.json` are untouched by this design.

## Testing strategy

All offline tests use the repo unittest conventions (`tests/postnord/`, module-level constant fixtures, mocked `lib.request`).

| Test | Asserts |
|------|---------|
| `test_create_shipment_request_with_code_option` | The serialized request carries the ctx resolution spec and no deliveryParty yet |
| `test_create_shipment_request_code_conflicts_with_details` | Field error naming both keys; `mock.assert_not_called()` |
| `test_create_shipment_request_code_wrong_service` | Field error naming service 19; no request |
| `test_create_shipment_resolves_code` | Proxy performs the nearest GET with the ruled parameters, then the rebuilt booking request equals the six-option wire fixture (deliveryParty 156, A7 appended) |
| `test_create_shipment_code_not_in_window` | Synthesized fault parses to `Message` with code `SERVICE_POINT_CODE_NOT_FOUND`; candidate ids listed; booking not sent |
| `test_create_shipment_lookup_auth_failure` | Lookup 403 surfaces as a carrier `Message`; booking not sent |
| Existing suites | `test_service_point_booking.py`, `test_servicepoints.py`, `test_shipment.py` unchanged and green |

Verification command: `.venv/bin/python -m unittest discover -f -s tests` from the repo root.

Sandbox verification is one booking against a resolved real point, run deliberately once per the repo's probe discipline (PostNord has no cancel; test bookings stay booked).

## Risk assessment

| Risk | Impact | Probability | Mitigation |
|------|--------|-------------|------------|
| Membership window rejects a valid far point | Caller friction | Medium | Documented escape hatch through the six explicit options |
| PostNord changes nearest-ranking or filter semantics | Wrong applicability signal | Low | Window and filters are constants in one module; sandbox probe re-verifies |
| Extra GET latency on the booking path | Slower one-click | Low | One GET, only when the option is present; nearest lookups are cheap and read-only |
| Synthesized fault masks a genuine carrier fault | Debugging confusion | Low | Distinct fault code; candidate ids in the message make the cause legible |

## Migration and rollback

The change is additive: without the new option, every code path behaves exactly as before.
No schema, mapper, settings, or connection-config change is involved.
Rollback is reverting the branch; no data or persisted shipments are affected.

## Amendment 2026-12-07: per-country typeId sets

The window ruling's single typeId set `4,6,24,25,37,38,44,46,54,61,2` is superseded.
Service Points v5 validates `typeId` per country and refused that set whole in test mode for SE, DK, FI, and NO, so the 2026-12-07 rulings replace it with a per-country map of the ids each country accepted with pickup points (SE `25,54,2`, DK `6,44,2`, FI `38,2`, NO `37,2`) and refuse a recipient country outside the map at build time.
The rulings, the evidence, and the fixtures are recorded in the design note ([docs/notes/integration/service-point-code-resolution.md](../docs/notes/integration/service-point-code-resolution.md), "Amendment 2026-12-07"); the window size, context, gate service, and the rest of the design stand.
