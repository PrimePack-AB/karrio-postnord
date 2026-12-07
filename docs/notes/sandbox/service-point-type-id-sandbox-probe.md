---
title: "PostNord service point typeId sandbox probe"
created: 2026-12-07
---

# PostNord service point typeId sandbox probe

*Grounding the typeId filter of `postnord_service_point_code` resolution in test-mode truth: which ids of the ruled `SERVICE_POINT_CODE_TYPE_IDS` set the Service Points v5 nearest lookup accepts for SE and for DK.*
*Repo-origin note, not ported from the fork: created 2026-12-07, evidencing the P9 typeId lookup round through the env-gated harness (segments in `sandbox_tests/postnord/test_p9_type_id_lookups.py`). Captures live under `$XDG_STATE_HOME/karrio-postnord/sandbox/` — `~/.local/state/karrio-postnord/sandbox/` at the default root — and are cited by run directory, file name, and sha256 only. Credentials are referenced by environment variable name only; no apikey, customer number, or application id value appears in this note.*

## Why the round ran

Sandbox probe P9 (`sandbox_tests/postnord/test_p9_service_point_code.py`) books one MyPack Collect (19) shipment resolved through `postnord_service_point_code`, after a pre-lookup that picks the nearest point to the recipient with the same query the connector runs.
On 2026-12-07 its first attempt failed in the probe itself before any call (the pre-lookup passed a payload dict where an address object is read; fixed in the probe).
The second attempt's pre-lookup reached PostNord and was refused with compositeFault `invalidTypeId` "Invalid typeId: 4 for countryCode: SE"; the probe captures only after that lookup, so that response was not written, no budget or one-shot marker was taken, and nothing was booked.
Since the connector's booking-time resolution sends the same query, every code-resolved SE booking in test mode would stop at the same fault.

## Method

The round ran through the same env-gated harness as P1–P8 (`sandbox_tests/`; method in [cn23-composition-sandbox-probe.md](cn23-composition-sandbox-probe.md)): `POSTNORD_SANDBOX=1` with the sandbox credentials, only `https://atapi2.postnord.com/`, and each segment fired once ever.
Every segment is a Service Points v5 `nearest/byaddress` GET through the connector's `find_service_points`, with the resolution query's parameters (`numberOfServicePoints=10`, `context=optionalservicepoint`, the recipient's country, postal code, city, and street) and only `typeId` varied; none books, so none draws on the booking budget.
Each address got three passes: each of the eleven ruled ids alone, the full ruled set `4,6,24,25,37,38,44,46,54,61,2`, and the ruled set minus every id that drew a fault alone.
The SE segments (`p9_type_id_*`) anchor on the P9 booking recipient, Kungsgatan 10, 41119 Göteborg; the DK segments (`p9_type_id_dk_*`) on Vesterbrogade 10, 1620 København V.
Both rounds are test mode; whether production answers the same is unverified.

## Results

| typeId | SE (Göteborg) | DK (København) |
|---|---|---|
| 4 | refused: `invalidTypeId` "Invalid typeId: 4 for countryCode: SE" | valid, empty: `API-400` "No service points found" |
| 6 | refused: `invalidTypeId` | accepted, 10 × Pakkeshop med salg |
| 24 | accepted, 1 × Postnord Inlämning | refused: `invalidTypeId` |
| 25 | accepted, 10 × Postombud | refused: `invalidTypeId` |
| 37 | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 38 | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 44 | refused: `invalidTypeId` | accepted, 10 × Pakkeshop |
| 46 | refused: `invalidTypeId` | valid, empty: `API-400` "No service points found" |
| 54 | accepted, 10 × Utlämningsställe | refused: `invalidTypeId` |
| 61 | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 2 | accepted, 10 × Parcel Box Location | accepted, 10 × Parcel Box Location |
| full ruled set | refused, one fault naming only typeId 4 | refused, one fault naming only typeId 24 |
| reduced set | `24,25,54,2`: accepted, 6 × Parcel Box Location + 4 × Postombud | `6,44,2`: accepted, 7 × Pakkeshop + 2 × Pakkeshop med salg + 1 × Parcel Box Location |

Every `invalidTypeId` message has the form "Invalid typeId: N for countryCode: CC" for the id and country sent.
A refused set draws a single fault naming one id, so a refused full set says nothing about the ids after it.
Every returned point's `type` object carries `groupTypeId`/`groupTypeName` (1 "Service agent" for 6, 24, 25, 44, 54; 2 "Service box" for 2), `typeId`, `typeName`, and `boxType`.
typeIds 4 and 46 are valid for DK, unlike for SE, where neither is valid, but no point of either type exists near the Copenhagen address; no response in the round carries a point of typeId 4 or 46, so the responses give no type name for either.
The filter is validated per country: no single id was accepted for both SE and DK except 2, and 37, 38, and 61 were refused for both.

## Captures

The SE round ran in run `20261207T134302Z` between 13:43:02 and 13:43:07 UTC, the DK round in run `20261207T134511Z` between 13:45:12 and 13:45:17 UTC.
The 26 responses are committed as `tests/postnord/fixtures/sandbox/p9-type-id-<case>.response.json` (`<case>` the id, `full`, or `reduced`, prefixed `dk-` for DK), all byte-identical to their captures; the lookups return no printouts.

| Run | File | sha256 |
|---|---|---|
| 20261207T134302Z | `001-p9_type_id_4.response.parsed.json` | `be68584308d11cfec2c24384d5d2535947843d266603ef8b396418f791cd2e0b` |
| 20261207T134302Z | `003-p9_type_id_6.response.parsed.json` | `997c44489fa2ff7f4b348c2b9bcff1daf0c54854538c7e7827981650f8d0a2b8` |
| 20261207T134302Z | `005-p9_type_id_24.response.parsed.json` | `b54468fe67020ac64e0a87baba1fa5b1aa28067f350ec9c6c179a3bd48104b37` |
| 20261207T134302Z | `007-p9_type_id_25.response.parsed.json` | `922b3575aac99687cb184c5e35d7557723e214381277c1a675a343c07ed7cd7e` |
| 20261207T134302Z | `009-p9_type_id_37.response.parsed.json` | `98a3c9cacd1addaf70433ca27cf7618aa5e6fa69f56c60e1eff2615f2cb79c86` |
| 20261207T134302Z | `011-p9_type_id_38.response.parsed.json` | `a7513bb57c216d0bd00c7d42afed97194f1123bd2702ff168e96348524592d5b` |
| 20261207T134302Z | `013-p9_type_id_44.response.parsed.json` | `936f4fbc93437690a67a5c7737f07568e1b056662dde03f6b4b2166594319293` |
| 20261207T134302Z | `015-p9_type_id_46.response.parsed.json` | `657de32a871c5b6237d54f10ba99220dbec03c0a0a92e7c9acebe87cf9d4011a` |
| 20261207T134302Z | `017-p9_type_id_54.response.parsed.json` | `0dd34f597ae1b61d95f40e5fe7d2babeee1400e0c8e6993e6c16ff3f2368d81b` |
| 20261207T134302Z | `019-p9_type_id_61.response.parsed.json` | `246b420162b45d9cd1caa0f532ec3ecec359d1cacee996206e7a122058531c22` |
| 20261207T134302Z | `021-p9_type_id_2.response.parsed.json` | `d6a62d11d38f932e59f569872ef9062816b30e19fe9c12508bb0f1c4b60e11c1` |
| 20261207T134302Z | `023-p9_type_id_full.response.parsed.json` | `be68584308d11cfec2c24384d5d2535947843d266603ef8b396418f791cd2e0b` |
| 20261207T134302Z | `025-p9_type_id_reduced.response.parsed.json` | `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197` |
| 20261207T134511Z | `001-p9_type_id_dk_4.response.parsed.json` | `e7c80d3d3bd688db7538e39e08138f18f367b2eac051c0dfe4a3947c977983ba` |
| 20261207T134511Z | `003-p9_type_id_dk_6.response.parsed.json` | `be9c68a41e6f4efa896737b16855da91ddcc19c09dd4f795ae78ade570a51fbb` |
| 20261207T134511Z | `005-p9_type_id_dk_24.response.parsed.json` | `97be00286a8b3624dc9618abd1ca15c9885442d0290068da27af6da6118160c6` |
| 20261207T134511Z | `007-p9_type_id_dk_25.response.parsed.json` | `c6f4c75deee8b76d4db237da310c7d7abb3530307f797df9284f4b0f89705acf` |
| 20261207T134511Z | `009-p9_type_id_dk_37.response.parsed.json` | `1c70de7f9e2c1135aed7aeb6ac48abfac576ef0b3134a76e3246cc09bb97dde0` |
| 20261207T134511Z | `011-p9_type_id_dk_38.response.parsed.json` | `8f5f7eab286505d3eea2cd738d118a1622821fae6f2f2f4c5d58efff3c550c21` |
| 20261207T134511Z | `013-p9_type_id_dk_44.response.parsed.json` | `936223fbf87f3d70aa43bcb58c559bea3f2f830b02292d0ab599568b1ab63f76` |
| 20261207T134511Z | `015-p9_type_id_dk_46.response.parsed.json` | `e7c80d3d3bd688db7538e39e08138f18f367b2eac051c0dfe4a3947c977983ba` |
| 20261207T134511Z | `017-p9_type_id_dk_54.response.parsed.json` | `2cbba9b04ff5cc389a953795d9572df091675e7278b2056d19439a6f9eea6b9a` |
| 20261207T134511Z | `019-p9_type_id_dk_61.response.parsed.json` | `31ae3366917c52b639a0a74b705b3dddf909300ee9a67b8e2d345cd08d9f06ee` |
| 20261207T134511Z | `021-p9_type_id_dk_2.response.parsed.json` | `b6de7e1767a326051197eb00ba717fa6f55f4e8362e9eb9313b17d86d46ba90a` |
| 20261207T134511Z | `023-p9_type_id_dk_full.response.parsed.json` | `97be00286a8b3624dc9618abd1ca15c9885442d0290068da27af6da6118160c6` |
| 20261207T134511Z | `025-p9_type_id_dk_reduced.response.parsed.json` | `d05f99796fed8517ab14b3e8590d94c85b08d05394eb2ddf0ee17e5e23d1ad3c` |
