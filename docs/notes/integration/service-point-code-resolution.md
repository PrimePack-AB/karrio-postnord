---
title: "PostNord service point code resolution at booking"
created: 2026-11-20
---

# PostNord service point code resolution at booking

*Design note for `options.postnord_service_point_code`, originating in this repository on 2026-11-20.*
*Repo-origin note, not ported from the fork. The authoritative design is the approved PRD ([PRDs/POSTNORD_SERVICE_POINT_CODE_RESOLUTION.md](../../../PRDs/POSTNORD_SERVICE_POINT_CODE_RESOLUTION.md)), whose eight product-owner rulings of 2026-11-20 this note records alongside the implementation; where wording could drift, the PRD wins.*

## What landed

A caller booking MyPack Collect (19) can pass a single shipment option, `postnord_service_point_code`, carrying a PostNord `servicePointId`.
The connector resolves the code to the six explicit `postnord_service_point_*` options through the Service Points v5 nearest lookup and books exactly as if the caller had passed them: same `deliveryParty` with `partyIdType` `"156"`, same automatic `A7` append.
Without the option nothing changes — the feature is additive per shipment, with no connection config.

The rulings behind the design (product owner, 2026-11-20):

- The resolution is connector-internal and lives in the proxy; no karrio core, server, serializer, or dashboard change.
- The membership window is the ten nearest points, `context=optionalservicepoint`, with type ids `4,6,24,25,37,38,44,46,54,61,2` (optional service points plus parcel boxes; excludes collect-in-store 51 and early collect 73). Superseded on 2026-12-07 by per-country sets; see "Amendment 2026-12-07" below.
- The implicit path is gated to service 19 (MyPack Collect); any other service refuses at build time.
- The code conflicts with the six explicit detail options: both present is a hard build-time error naming both keys, with no value-equality exemption.
- The lookup anchors on the recipient address only (`nearest/byaddress`); no coordinate anchor exists on the booking path.
- Match is the stripped exact code against the normalized point `id`; `servicePointId` values are unique within a country, so the first match wins.
- On a hit the synthesis uses the point's delivery address (the EDI/label address), not the visiting address; a matched point missing an address member is treated as not found.
- On a miss the proxy synthesizes a `SERVICE_POINT_CODE_NOT_FOUND` composite fault naming the window's candidate ids, parsed through the shared error parser — the `entry_code` build-fault precedent: a resolution failure never reaches PostNord.

## Implementation map

- `karrio/providers/postnord/units.py` — the option member (`servicepointCode`, inert wire code), the `SERVICE_POINT_CODE_OPTIONS` exclusion set beside `SERVICE_POINT_DETAIL_OPTIONS`, and the `SERVICE_POINT_CODE_*` constants (gate service `19`, window 10, context, the per-country type id map, fault code).
- `karrio/providers/postnord/shipment/create.py` — build-time conflict, service, and recipient-country gates (`_service_point_code_error`, a `FieldError` naming the option and the offending keys or country), and the ctx resolution spec `{code, payload}` stashed on the request when a code is present; the first-pass request carries no `deliveryParty`.
- `karrio/providers/postnord/service_points.py` — `service_point_resolution_request` (the ruled nearest query from the recipient address, with the recipient country's type id set; the karrio address's single street line goes out as `streetName`, the spec's optional street) and `match_service_point_code` (stripped exact match requiring the complete synthesis set).
- `karrio/mappers/postnord/proxy.py` — `_resolve_service_point_code`: the GET, the match, the synthesis (`_service_point_code_options`), and the rebuild by re-invoking `create_shipment_request` on the enriched payload (`attr.evolve` drops the code option and injects the six), so `deliveryParty` and A7 flow through the unchanged builder; failures return `_fault_response` bodies for the shared error parser.
- `tests/postnord/test_service_point_code_booking.py` — the offline suite: build-time gates (conflict, wrong service), the ctx spec, the resolved wire request equal to the six-option form, the not-in-window fault with candidate ids, the incomplete-address-as-not-found case, and the lookup 403 as a carrier message.

## Failure taxonomy

| Failure | When | Shape |
|---------|------|-------|
| Code beside an explicit detail option | Build time | `FieldError` naming `postnord_service_point_code` and the offending explicit keys; no lookup, no booking |
| Service other than 19 | Build time | `FieldError` naming the option and service 19; no lookup, no booking |
| Recipient country without a confirmed type id set | Build time | `FieldError` naming the option, the mapped countries, and the recipient country; no lookup, no booking |
| Code outside the ten-nearest window, empty window, or matched point missing an address member | Proxy, after the GET | `SERVICE_POINT_CODE_NOT_FOUND` message listing the window's candidate ids; no booking |
| Lookup transport failure | Proxy | synthesized `message` body through the shared error parser; no booking |
| Lookup auth failure (for example 403) | Proxy | the lookup's error body through the shared error parser, carrier message; no booking |

## Evidence status

The offline suite covers the resolution end to end against mocked carrier calls; the wire-equality test pins the rebuilt booking body to the six-option form byte for byte (minus `messageDate`).
The live sandbox verification — sandbox probe P9, `sandbox_tests/postnord/test_p9_service_point_code.py` — books one code-resolved 19 shipment whose code is the nearest point to the recipient, taken from the same budget-free lookup the connector runs.
Its first 2026-12-07 attempt stopped at that pre-lookup, before any budget or marker was taken: test mode refused the ruled typeId set for SE with `invalidTypeId` "Invalid typeId: 4 for countryCode: SE", and the connector's resolution sends the same query, so in test mode every code-resolved SE booking stops at the lookup.
The typeId lookup round that followed ([sandbox/service-point-type-id-sandbox-probe.md](../sandbox/service-point-type-id-sandbox-probe.md); fixtures `tests/postnord/fixtures/sandbox/p9-type-id-*.response.json`, test mode) found the filter validated per country: of the ruled ids, SE accepts only 24, 25, 54, and 2, and DK accepts 6, 44, and 2, takes 4 and 46 as valid but finds no such points near Copenhagen, and refuses the rest; a set containing any refused id is refused whole.
The same round from Helsinki and Oslo found FI accepting only 38 and 2 and NO only 37 and 2; the rulings that followed are the amendment below.
On the per-country sets P9 then fired once and was accepted (test mode; `tests/postnord/fixtures/sandbox/p9-service-point-code.response.json`, recorded in [sandbox/service-point-type-id-sandbox-probe.md](../sandbox/service-point-type-id-sandbox-probe.md) "P9 booking"): the connector resolved code `233274`, the nearest point to the Göteborg recipient, through the SE set `25,54,2` and booked MyPack Collect (19) with it as `deliveryParty` (`partyIdType` `"156"`) and `A3` plus `A7`, drawing `printoutComposition` `{label: 1}` and the log-mode SAE-BR-25062401 fault P8 also drew.
The resolution is evidenced for SE only; DK, FI, and NO rest on their lookup fixtures, with no booking.
Per the repo's evidence rules, the README's sandbox claims about the resolution cite these committed fixtures and say inline that they are test mode.

## Amendment 2026-12-07: per-country type id sets

This amends the PRD's membership-window ruling (the single type id set); the PRD carries a pointer here.
The user's rulings of 2026-12-07:

- `SERVICE_POINT_CODE_TYPE_IDS` is a read-only per-country map, each set holding the ids PostNord accepted for that country and that returned pickup points: SE `25,54,2`, DK `6,44,2`, FI `38,2`, NO `37,2`.
- SE `24` is excluded although accepted: its one point near Göteborg was a drop-off counter ("Postnord Inlämning"), not a MyPack Collect pickup point. DK `4` and `46` are excluded: valid for DK, but they returned no points.
- A recipient country outside the map is refused at build time, fail-closed, with a `FieldError` naming the option and the country, beside the service-19 and conflict gates; no lookup is sent.
- `ServicePointType` stays unchanged; typeId `46` keeps no member (see "Follow-ups").

The evidence is test mode only: the lookup round in [sandbox/service-point-type-id-sandbox-probe.md](../sandbox/service-point-type-id-sandbox-probe.md), with 52 committed lookup responses under `tests/postnord/fixtures/sandbox/p9-type-id-*.response.json` (SE unprefixed, DK, FI, and NO prefixed `dk-`, `fi-`, `no-`).
`tests/postnord/test_service_point_code_booking.py` pins each mapped country's query set and the build-time refusal of an unmapped country.

## Follow-ups

Two adjacent gaps surfaced by this work were left untouched on its branch and taken up on `service-point-followups`:

- Done: `parse_service_points_response` parsed errors only from the `servicePointInformationResponse` wrapper, so a gateway 403 envelope (the API-gateway `{"error": ...}` body an unauthorized key answers with) was swallowed on the `find_service_points` consumer path. It now hands both the wrapper and the top-level body to the shared error parser, as tracking does, so the envelope comes back as the authorization message with no points; the code-resolution proxy picks the wrapper as its fault body when the wrapper carries the fault and the full body otherwise, instead of parsing the body a second time. `tests/postnord/test_servicepoints.py` `test_parse_gateway_forbidden_response` pins the envelope; the existing normal and wrapper-fault tests pin the unchanged paths.
- Closed 2026-12-07, unchanged by ruling: `ServicePointType` has no member for typeId `46`. The earlier reading that the swagger gives `46` no meaning was wrong: Service Points V5 5.0.14 (`vendor/servicepoints-v5.swagger.json`) lists `**46** - Cancelled (DK)` in the `typeId` parameter description of all four operations that take it (nearest by address, nearest by coordinates, information, counts), the same label it gives `4`, which the enum already names `cancelled_dk`. No other vendor document carries typeId `46`, and no committed lookup response contains a point of that type (the P9 typeId round's `46` lookups are refused for SE, FI, and NO and empty for DK). The 2026-12-07 ruling leaves the enum unchanged, and the per-country resolution map carries no `46`.
