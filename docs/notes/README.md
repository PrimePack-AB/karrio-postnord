---
title: "Working notes"
---

These notes are ephemeral working material, excluded from the published documentation.
Each entry gives the note's purpose, its status, the date it was created, and the date of the last commit that changed it.
An active note is maintained against current evidence; a historical note records a closed loop or an unimplemented design, kept for provenance.

The notes ported from the Joaqim/karrio fork (branch `docs-openspec`) were all brought into this repository on 2026-10-13, which is the last-changed date for every ported row.
Each ported note's header carries its fork origin path and the fork-side creation and last-change dates.
Where ported content has since been superseded by connector changes, the note carries a dated "Ported-note update" paragraph rather than a silent edit.
Notes originating in this repository carry their own creation dates and say so in their headers.
`integration/` holds design, mapping, and fact notes; `sandbox/` holds probe and verification records against PostNord hosts; `plans/` holds implementation plans.

| Note | Purpose | Status | Created | Last changed |
|------|---------|--------|---------|--------------|
| [integration/customs-at-booking.md](integration/customs-at-booking.md) | How unified `customs` data becomes the booking's customs structure: branch selection, EU VAT area, invoice field sources, fail-fast errors | active | 2026-09-25 | 2026-10-13 |
| [integration/customs-declaration-proxy.md](integration/customs-declaration-proxy.md) | Guide: submitting a post-booking customs declaration through the connector's declaration proxy | active | 2026-09-28 | 2026-10-13 |
| [integration/customs-declaration-sdk-guide.md](integration/customs-declaration-sdk-guide.md) | How a karrio caller supplies the unified fields that produce a booking-time CN22 | active | 2026-09-28 | 2026-10-13 |
| [integration/locale-notification-findings.md](integration/locale-notification-findings.md) | Booking vs tracking locale semantics, notification additional services, and the `en` default divergence | active | 2026-09-28 | 2026-10-13 |
| [integration/nvit-customs-facts.md](integration/nvit-customs-facts.md) | Norwegian goods-in-transit (NVIT) requirements and the declaration branches' capability against them | active | 2026-09-28 | 2026-10-13 |
| [integration/postnord-brev-port-paye-design.md](integration/postnord-brev-port-paye-design.md) | Design for the `postnord_brev` no-API carrier: port payé First Class letters, local SVG label, guards, franking-asset licensing | active | 2026-11-10 | 2026-11-10 |
| [integration/service-point-code-resolution.md](integration/service-point-code-resolution.md) | Booking-time resolution of `postnord_service_point_code` into the six explicit options through the nearest lookup; product rulings, failure taxonomy, evidence status | active | 2026-11-20 | 2026-11-20 |
| [plans/2026-11-10-postnord-brev.md](plans/2026-11-10-postnord-brev.md) | Task-by-task implementation plan for the `postnord_brev` carrier (TDD, from the design note) | active | 2026-11-10 | 2026-11-10 |
| [integration/swagger-ingestion-findings.md](integration/swagger-ingestion-findings.md) | Synthesis of the API-spec ingestion pass: dead ends (cancel), the service-code catalog, and discovered capabilities | active | 2026-06-24 | 2026-10-13 |
| [integration/conformance-ralph-report.md](integration/conformance-ralph-report.md) | Closed measure→fix→commit loop that drove the connector to upstream conformance (4 defects to 0) | historical | 2026-06-24 | 2026-10-13 |
| [integration/credential-verification-design.md](integration/credential-verification-design.md) | Unimplemented design for per-product credential verification probes | historical | 2026-09-28 | 2026-10-13 |
| [sandbox/booking-printout-composition-verification.md](sandbox/booking-printout-composition-verification.md) | Live and sandbox printout captures behind the composed-label (CN22-in-label) stamping design | active | 2026-09-28 | 2026-10-13 |
| [sandbox/cn23-composition-sandbox-probe.md](sandbox/cn23-composition-sandbox-probe.md) | Env-gated sandbox probes P1–P5: first CN23-composed capture (91 + inline CN23), the 18-to-AL allocation fault, the no-customs applicationId gate, and application-linked acceptance | active | 2026-10-19 | 2026-10-19 |
| [sandbox/customs-declaration-live-verification.md](sandbox/customs-declaration-live-verification.md) | Live verification of booking-time CN22 carriage, the id taxonomy, post-booking declarations, and standalone retrieval | active | 2026-09-21 | 2026-10-13 |
| [sandbox/customs-invoice-live-verification.md](sandbox/customs-invoice-live-verification.md) | Sandbox gate and production probe for the customs-invoice branch (registration-rule outcome, composed invoice) | active | 2026-09-25 | 2026-10-13 |
| [sandbox/phone-number-policy-sandbox-probe.md](sandbox/phone-number-policy-sandbox-probe.md) | Sandbox probe P8: party phones under `postnord_phone_number_policy` on 17 and 18, test mode accepting 18 without a consignee phone, and the log-mode SAE-BR-25062401 application id fault | active | 2026-11-09 | 2026-11-09 |
| [sandbox/service-point-type-id-sandbox-probe.md](sandbox/service-point-type-id-sandbox-probe.md) | P9 typeId lookup round: which ids of the ruled `postnord_service_point_code` typeId set the Service Points v5 nearest lookup accepts for SE, DK, FI, and NO in test mode, the per-country map ruled from it, and the accepted P9 code-resolved MyPack Collect booking | active | 2026-12-07 | 2026-12-07 |
| [sandbox/service-point-auto-select-sandbox-probe.md](sandbox/service-point-auto-select-sandbox-probe.md) | Sandbox probe P10: an accepted MyPack Collect booking with `postnord_service_point_auto_select` and no code, booked to the first point of the connector's nearest lookup and reported as `meta.service_point` | active | 2026-12-11 | 2026-12-11 |
| [sandbox/pickup-sandbox-probes.md](sandbox/pickup-sandbox-probes.md) | Sandbox probes P1–P2c that shaped the pickup booking request (usage code, service code 0, no consignee) | active | 2026-10-13 | 2026-10-13 |
| [sandbox/zpl-label-encoding.md](sandbox/zpl-label-encoding.md) | Live capture contradicting the swagger's base64-only ZPL encoding, and the connector's normalization | active | 2026-09-03 | 2026-10-13 |
