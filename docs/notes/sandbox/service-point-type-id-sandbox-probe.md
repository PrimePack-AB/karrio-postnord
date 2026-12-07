---
title: "PostNord service point typeId sandbox probe"
created: 2026-12-07
---

# PostNord service point typeId sandbox probe

*Grounding `postnord_service_point_code` resolution in test-mode truth: which ids of the then-ruled single `SERVICE_POINT_CODE_TYPE_IDS` set the Service Points v5 nearest lookup accepts for SE, DK, FI, and NO, and the P9 code-resolved booking on the per-country sets ruled from them.*
*Repo-origin note, not ported from the fork: created 2026-12-07, evidencing the P9 typeId lookup round and the P9 booking through the env-gated harness (segments in `sandbox_tests/postnord/test_p9_type_id_lookups.py` and `sandbox_tests/postnord/test_p9_service_point_code.py`). Captures live under `$XDG_STATE_HOME/karrio-postnord/sandbox/` — `~/.local/state/karrio-postnord/sandbox/` at the default root — and are cited by run directory, file name, and sha256 only. Credentials are referenced by environment variable name only; no apikey, customer number, or application id value appears in this note.*

## Why the round ran

Sandbox probe P9 (`sandbox_tests/postnord/test_p9_service_point_code.py`) books one MyPack Collect (19) shipment resolved through `postnord_service_point_code`, after a pre-lookup that picks the nearest point to the recipient with the same query the connector runs.
On 2026-12-07 its first attempt failed in the probe itself before any call (the pre-lookup passed a payload dict where an address object is read; fixed in the probe).
The second attempt's pre-lookup reached PostNord and was refused with compositeFault `invalidTypeId` "Invalid typeId: 4 for countryCode: SE"; the probe captures only after that lookup, so that response was not written, no budget or one-shot marker was taken, and nothing was booked.
Since the connector's booking-time resolution sends the same query, every code-resolved SE booking in test mode would stop at the same fault.

## Method

The round ran through the same env-gated harness as P1–P8 (`sandbox_tests/`; method in [cn23-composition-sandbox-probe.md](cn23-composition-sandbox-probe.md)): `POSTNORD_SANDBOX=1` with the sandbox credentials, only `https://atapi2.postnord.com/`, and each segment fired once ever.
Every segment is a Service Points v5 `nearest/byaddress` GET through the connector's `find_service_points`, with the resolution query's parameters (`numberOfServicePoints=10`, `context=optionalservicepoint`, the recipient's country, postal code, city, and street) and only `typeId` varied; none books, so none draws on the booking budget.
Each address got three passes: each of the eleven ruled ids alone, the full ruled set `4,6,24,25,37,38,44,46,54,61,2`, and the ruled set minus every id that drew a fault alone.
The SE segments (`p9_type_id_*`) anchor on the P9 booking recipient, Kungsgatan 10, 41119 Göteborg; the DK segments (`p9_type_id_dk_*`) on Vesterbrogade 10, 1620 København V; the FI segments (`p9_type_id_fi_*`) on Mannerheimintie 10, 00100 Helsinki; the NO segments (`p9_type_id_no_*`) on Karl Johans gate 10, 0154 Oslo.
All rounds are test mode; whether production answers the same is unverified.

## Results

| typeId | SE (Göteborg) | DK (København) | FI (Helsinki) | NO (Oslo) |
|---|---|---|---|---|
| 4 | refused: `invalidTypeId` "Invalid typeId: 4 for countryCode: SE" | valid, empty: `API-400` "No service points found" | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 6 | refused: `invalidTypeId` | accepted, 10 × Pakkeshop med salg | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 24 | accepted, 1 × Postnord Inlämning | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 25 | accepted, 10 × Postombud | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 37 | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` | accepted, 10 × Servicepartner |
| 38 | refused: `invalidTypeId` | refused: `invalidTypeId` | accepted, 10 × Hämtställe | refused: `invalidTypeId` |
| 44 | refused: `invalidTypeId` | accepted, 10 × Pakkeshop | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 46 | refused: `invalidTypeId` | valid, empty: `API-400` "No service points found" | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 54 | accepted, 10 × Utlämningsställe | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 61 | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` | refused: `invalidTypeId` |
| 2 | accepted, 10 × Parcel Box Location | accepted, 10 × Parcel Box Location | accepted, 10 × Parcel Box Location | accepted, 10 × Parcel Box Location |
| full ruled set | refused, one fault naming only typeId 4 | refused, one fault naming only typeId 24 | refused, one fault naming only typeId 4 | refused, one fault naming only typeId 4 |
| reduced set | `24,25,54,2`: accepted, 6 × Parcel Box Location + 4 × Postombud | `6,44,2`: accepted, 7 × Pakkeshop + 2 × Pakkeshop med salg + 1 × Parcel Box Location | `38,2`: accepted, 7 × Parcel Box Location + 3 × Hämtställe | `37,2`: accepted, 6 × Servicepartner + 4 × Parcel Box Location |

Every `invalidTypeId` message has the form "Invalid typeId: N for countryCode: CC" for the id and country sent.
A refused set draws a single fault naming one id, so a refused full set says nothing about the ids after it.
Every returned point's `type` object carries `groupTypeId`/`groupTypeName` (1 "Service agent" for 6, 24, 25, 37, 38, 44, 54; 2 "Service box" for 2), `typeId`, `typeName`, and `boxType`.
typeIds 4 and 46 are valid for DK, unlike for SE, FI, and NO, where neither is valid, but no point of either type exists near the Copenhagen address; no response in the round carries a point of typeId 4 or 46, so the responses give no type name for either.
The filter is validated per country: 2 is the only id accepted in all four countries, every other accepted id was accepted in one country only, and 61 was refused everywhere.
The swagger's labels match the per-country acceptance: 25, 54, and 24 are listed as SE types, 6 and 44 as DK, 37 as Servicepoint (NOR), and 38 as Servicepoint (FIN) (Service Points V5 5.0.14, `typeId` parameter).

## Outcome

Per the user's rulings of 2026-12-07, `SERVICE_POINT_CODE_TYPE_IDS` became a per-country map of the ids each country accepted with pickup points: SE `25,54,2`, DK `6,44,2`, FI `38,2`, NO `37,2`.
SE 24 is left out although accepted, because its one point is a drop-off counter ("Postnord Inlämning", swagger "Business Centre (SE)"), not a MyPack Collect pickup point; DK 4 and 46 are left out because they return no points.
A recipient country outside the map is refused at build time; the design note ([integration/service-point-code-resolution.md](../integration/service-point-code-resolution.md)) records the rulings.

## Captures

The SE round ran in run `20261207T134302Z` between 13:43:02 and 13:43:07 UTC, the DK round in run `20261207T134511Z` between 13:45:12 and 13:45:17 UTC, and the FI and NO rounds in run `20261207T134808Z` between 13:48:09 and 13:48:16 UTC.
The 52 responses are committed as `tests/postnord/fixtures/sandbox/p9-type-id-<case>.response.json` (`<case>` the id, `full`, or `reduced`, prefixed `dk-`, `fi-`, or `no-` outside SE), all byte-identical to their captures; the lookups return no printouts.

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
| 20261207T134808Z | `001-p9_type_id_fi_4.response.parsed.json` | `c75694de05da9fc0075d9a19a26b668961790f0830941c7d743862298ea1215d` |
| 20261207T134808Z | `003-p9_type_id_fi_6.response.parsed.json` | `47826be326f34e1695d219103e3a006ff524280cf56afb781f416b3d2c9a1341` |
| 20261207T134808Z | `005-p9_type_id_fi_24.response.parsed.json` | `f55b3535a80daa798d105009135667c1f5f0b8ceae12091827ecac918f85dc59` |
| 20261207T134808Z | `007-p9_type_id_fi_25.response.parsed.json` | `254bb4acdda43d6e0d0d4d963f8f527ac8230089dde4ff34654acb32d278e5c4` |
| 20261207T134808Z | `009-p9_type_id_fi_37.response.parsed.json` | `771e0225c2583d194f197db9f530048a57e92233a024c3637314a37f5041c1f6` |
| 20261207T134808Z | `011-p9_type_id_fi_38.response.parsed.json` | `98d12b27f3987ab69e00afe8e9c09a3071edb5c655e5ee720bd3b8e28541f1c3` |
| 20261207T134808Z | `013-p9_type_id_fi_44.response.parsed.json` | `8dd52f9c841744e5db4bcf2a8efbcfaafc16a78a86fd3c8ea9054365a40f52f6` |
| 20261207T134808Z | `015-p9_type_id_fi_46.response.parsed.json` | `328ccfdb6cf24bf308201038f021470bc25315ffd78816e61bcc0e72c7654341` |
| 20261207T134808Z | `017-p9_type_id_fi_54.response.parsed.json` | `c0cca8a295964b33a2b36f93b89081e0cb626e06a74d2dd41500b847cf94cfda` |
| 20261207T134808Z | `019-p9_type_id_fi_61.response.parsed.json` | `b48924d4964d8c63c2aa845ab402766e950ce34d83355d23e8a4d54e20398169` |
| 20261207T134808Z | `021-p9_type_id_fi_2.response.parsed.json` | `7fdd809c142700ad72f191b6358316cd7e9252a203196ed971a8ecaf36a51bfc` |
| 20261207T134808Z | `027-p9_type_id_no_4.response.parsed.json` | `5bad95be8a1ced1cb3902ffb5861336c1cac14c16f6a07dc040fdca2724393d8` |
| 20261207T134808Z | `029-p9_type_id_no_6.response.parsed.json` | `a7dd7b8e1fca7d8070e194f75437b7c07cab26b223c0ee40d492a7eeba7181b2` |
| 20261207T134808Z | `031-p9_type_id_no_24.response.parsed.json` | `7e757f861b7e4e893bff340f53a278fd41db4252e0b13e2d3e072debebcf6f03` |
| 20261207T134808Z | `033-p9_type_id_no_25.response.parsed.json` | `51c8ec673283b8d71812e54832017e1a3927fb1438e67ed4629f87daf226b971` |
| 20261207T134808Z | `035-p9_type_id_no_37.response.parsed.json` | `13cb85c38a6a89b83ca61e3ca9c9a97e009c736a93ce9a48207a7179cc5a4c2f` |
| 20261207T134808Z | `037-p9_type_id_no_38.response.parsed.json` | `1c6d5d09bc857f254c880f8304d443ac8fd07aece98178fa9f9f6de530f63eb0` |
| 20261207T134808Z | `039-p9_type_id_no_44.response.parsed.json` | `7537cf267ab0c6a62e14ae349cbb08c81a1cef1a414e691639e7670d7d1ed90f` |
| 20261207T134808Z | `041-p9_type_id_no_46.response.parsed.json` | `8331f22772cc484292aa05a3792a24efaaf7c79308b4148aa842b565636e09e0` |
| 20261207T134808Z | `043-p9_type_id_no_54.response.parsed.json` | `ee5461e1a5e0c47dc47ab9189d09bca98988bd32e35074c9f1842b5b32824cbe` |
| 20261207T134808Z | `045-p9_type_id_no_61.response.parsed.json` | `869558370b92fe50bb519612c17adbb9f53fa6d9b230354cdea47f61252f664e` |
| 20261207T134808Z | `047-p9_type_id_no_2.response.parsed.json` | `5be36561c091df42cd757d46cfd7fb9e98da0e073e77b45647501a83500b0d9f` |
| 20261207T134808Z | `023-p9_type_id_fi_full.response.parsed.json` | `c75694de05da9fc0075d9a19a26b668961790f0830941c7d743862298ea1215d` |
| 20261207T134808Z | `025-p9_type_id_fi_reduced.response.parsed.json` | `313e0201fda6f71d81a51bea22d277e195a7b60c118ee70507920e8d634d0add` |
| 20261207T134808Z | `049-p9_type_id_no_full.response.parsed.json` | `5bad95be8a1ced1cb3902ffb5861336c1cac14c16f6a07dc040fdca2724393d8` |
| 20261207T134808Z | `051-p9_type_id_no_reduced.response.parsed.json` | `09bff4302a8cf49a1936d9c31c68643da4b8980cbe643022d2a080680b656987` |

## P9 booking

With the per-country map in place, P9 fired once on 2026-12-07 in run `20261207T135110Z`, drawing one booking from the default budget of four.
Its pre-lookup and the connector's resolution lookup sent the same SE query (`typeId=25,54,2`, ten nearest from Kungsgatan 10, 41119 Göteborg), and both responses are byte-identical to the committed `p9-type-id-reduced.response.json` lookup (sha256 `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197`): the excluded 24 point is not among the ten nearest, so the window was unchanged.
The nearest point, servicePointId `233274` ("Hemköp Linnegatan", typeId 25, delivery address Linnégatan 36A, 41304 Göteborg), was passed as `postnord_service_point_code`; the connector matched it and sent the MyPack Collect (19) booking with it as `deliveryParty` (`partyIdentification` `233274`, `partyIdType` `"156"`) and additional services `A3` and `A7`, as the captured request records.
PostNord accepted the booking: status OK, bookingId `ILPN0010NCHA8PAXOGJOVVQQLYZPLC`, item id `00173215400197304072`, printId `6c875eb6550447bc84511a909c7d37e0`, `printoutComposition` `{label: 1}`, one one-page PDF, and the log-mode fault SAE-BR-25062401 "Invalid Customer Number for Application Id" that every P8 booking also drew.
The label's text carries the point's name and street; its content is not reproduced here.
The booking response is committed as `tests/postnord/fixtures/sandbox/p9-service-point-code.response.json`, byte-identical to its capture; the printout stays in the run directory only.

| Run | File | sha256 |
|---|---|---|
| 20261207T135110Z | `001-p9_service_point_code_nearest.response.parsed.json` | `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197` |
| 20261207T135110Z | `002-p9_service_point_code.response.parsed.json` | `643376d976d54fe30c4e7f9c1afbc8bd12e7656df55601b81d7be15cb9eba197` |
| 20261207T135110Z | `003-p9_service_point_code.response.parsed.json` | `e0cc7566d23bf931edf7c660e18e34ae953a8086b3f958486dc92dec50187491` |
| 20261207T135110Z | `003-p9_service_point_code.printout01.pdf` | `d57b564b4c94a92aa94b93a97897d7382bd2dca277e6f933076983e7731708c8` |
