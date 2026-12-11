---
title: "PostNord service point auto-select sandbox probe"
created: 2026-12-11
---

# PostNord service point auto-select sandbox probe

*Grounding `postnord_service_point_auto_select` in test-mode truth: a MyPack Collect (19) booking with the option set and no code books the first point of the connector's nearest lookup and reports it as `meta.service_point`.*
*Repo-origin note, created 2026-12-11, evidencing sandbox probe P10 through the env-gated harness (segment in `sandbox_tests/postnord/test_p10_service_point_auto_select.py`). Captures live under `$XDG_STATE_HOME/karrio-postnord/sandbox/` — `~/.local/state/karrio-postnord/sandbox/` at the default root — and are cited by run directory, file name, and sha256 only. Credentials are referenced by environment variable name only; no apikey, customer number, or application id value appears in this note.*

## Method

The probe ran through the same env-gated harness as P1–P9 (method in [cn23-composition-sandbox-probe.md](cn23-composition-sandbox-probe.md)): `POSTNORD_SANDBOX=1` with the sandbox credentials from the repository's `.env`, only `https://atapi2.postnord.com/`, and the segment fired once.
It first ran the connector's nearest query directly for the Göteborg recipient (Kungsgatan 10, 41119 Göteborg, SE; ten nearest, `context=optionalservicepoint`, `typeId=25,54,2`) and took the first complete point as the expected choice, then booked one Stockholm to Göteborg MyPack Collect shipment with `postnord_service_point_auto_select` true, `sms_notification` true, and no service point code or explicit point.

## Result

P10 fired once on 2026-12-11 in run `20261211T154814Z`, drawing one booking from the default budget of four.
The probe's direct lookup and the connector's own lookup sent the same query, and both responses are byte-identical to the committed `p9-type-id-reduced.response.json` and to P9's lookups of 2026-12-07 (sha256 `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197`): ten points in ascending `routeDistance`, the first servicePointId `233274` ("Hemköp Linnegatan", typeId 25, 1192 m, delivery address Linnégatan 36A, 41304 Göteborg).
The connector booked that point: the captured booking request carries it as `deliveryParty` (`partyIdentification` `233274`, `partyIdType` `"156"`) with additional services `A3` and `A7`.
PostNord accepted the booking: status OK, bookingId `ILPN0010NJZ44NFLCDTDNUYJJSLNXJ`, item id `00173215400197409524`, printId `512249d011164d199dd51af47fb35345`, `printoutComposition` `{label: 1}`, one PDF, and the log-mode fault SAE-BR-25062401 "Invalid Customer Number for Application Id" that P8 and P9 also drew.
The parsed shipment's `meta.service_point` was `{id: "233274", name: "Hemköp Linnegatan", street: "Linnégatan 36A", postal_code: "41304", city: "GÖTEBORG", country_code: "SE", auto_selected: true}`.
The booking response is committed as `tests/postnord/fixtures/sandbox/p10-service-point-auto-select.response.json`, byte-identical to its capture; the printout stays in the run directory only.

The first point here is an agent (typeId 25), so the probe does not evidence a parcel locker being booked first; that case rests on the offline tests.
No empty search window was probed: the `SERVICE_POINT_NOT_FOUND` path rests on the offline tests, including test mode's HTTP 400 `API-400` "No service points found" answer recorded in `p9-type-id-dk-4.response.json`.

| Run | File | sha256 |
|---|---|---|
| 20261211T154814Z | `001-p10_service_point_auto_select_nearest.response.parsed.json` | `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197` |
| 20261211T154814Z | `002-p10_service_point_auto_select.response.parsed.json` | `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197` |
| 20261211T154814Z | `003-p10_service_point_auto_select.request.json` | `af64482b3476a7649436ddb3e3692c73ea18d38bce51208c8e45c8fdc05e4337` |
| 20261211T154814Z | `003-p10_service_point_auto_select.response.parsed.json` | `f72480b1e0a937f80d217b5f83d29524d319fed095e09ec55e9bb976839b41b1` |
| 20261211T154814Z | `003-p10_service_point_auto_select.printout01.pdf` | `633cf7fb5dabe745d4540034d3ccc7f6793ce86f0ee1623b0e41c660df3d0af6` |
