"""Sandbox segments ``p9_type_id_*``: the resolution lookup per typeId, lookups only.

The first P9 run was refused before booking: the booking-time nearest
lookup ``postnord_service_point_code`` runs (``SERVICE_POINT_CODE_TYPE_IDS``,
the swagger's recommended optionalservicepoint set) answered
``invalidTypeId`` "Invalid typeId: 4 for countryCode: SE". These segments
send the same Service Points v5 nearest byaddress GET from the same
Göteborg recipient (ten nearest, context optionalservicepoint) with the
typeId filter varied: each ruled id alone, the full ruled set, and the
ruled set minus every id refused alone. Each lookup is its own one-shot
segment; none books, so none draws on the booking budget. The reduced set
fires only when at least one id was refused alone in this run and some
were accepted; otherwise it skips without burning its marker.
"""

import typing
import unittest

import karrio.core.models as models
import karrio.lib as lib
import karrio.providers.postnord.service_points as service_points
import karrio.providers.postnord.units as provider_units

from . import harness, payloads

SEGMENT_PREFIX = "p9_type_id"
RULED_IDS: typing.Tuple[str, ...] = tuple(
    provider_units.SERVICE_POINT_CODE_TYPE_IDS.split(",")
)


def lookup_request(type_ids: typing.Sequence[str], settings) -> lib.Serializable:
    recipient = lib.to_object(models.Address, payloads.GOTHENBURG)
    return service_points.service_points_request(
        dict(
            country_code=recipient.country_code,
            postal_code=recipient.postal_code,
            city=recipient.city,
            street_name=recipient.address_line1,
            number_of_points=provider_units.SERVICE_POINT_CODE_WINDOW_SIZE,
            type_id=",".join(type_ids),
            context=provider_units.SERVICE_POINT_CODE_CONTEXT,
        ),
        settings,
    )


def outcome(body: typing.Any) -> dict:
    """Faults and the returned points' types of one lookup response body."""
    information = (
        (body or {}).get("servicePointInformationResponse") or {}
        if isinstance(body, dict)
        else {}
    )
    faults = [
        dict(code=fault.get("faultCode"), message=fault.get("explanationText"))
        for fault in ((information.get("compositeFault") or {}).get("faults") or [])
    ]
    if isinstance(body, dict) and not information:
        faults.append(dict(code=body.get("code"), message=body.get("message")))
    points = information.get("servicePoints") or []
    return dict(
        faults=faults,
        point_count=len(points),
        point_types=[
            dict(
                servicePointId=point.get("servicePointId"),
                type=point.get("type"),
            )
            for point in points
        ],
    )


class TestSandboxP9TypeIdLookups(unittest.TestCase):
    session: harness.Session
    refused: typing.List[str] = []
    accepted: typing.List[str] = []

    @classmethod
    def setUpClass(cls):
        cls.session = harness.require_segment(SEGMENT_PREFIX)

    def _lookup(self, segment: str, type_ids: typing.Sequence[str]) -> dict:
        harness.require_fire(self, self.session, segment)
        gateway = self.session.gateway()
        response = gateway.proxy.find_service_points(
            lookup_request(type_ids, gateway.settings)
        )
        _, messages = service_points.parse_service_points_response(
            response, gateway.settings
        )
        bodies = self.session.capture_gateway_calls(gateway, segment)
        result = dict(
            type_ids=list(type_ids),
            messages=lib.to_dict(messages),
            calls_captured=len(bodies),
            **outcome(bodies[-1] if bodies else None),
        )
        self.session.write_result(segment, result)
        return result

    def test_1_each_id_alone(self):
        for type_id in RULED_IDS:
            with self.subTest(type_id=type_id):
                result = self._lookup(f"{SEGMENT_PREFIX}_{type_id}", [type_id])
                refused = bool(result["messages"]) or bool(result["faults"])
                (self.refused if refused else self.accepted).append(type_id)

    def test_2_full_ruled_set(self):
        self._lookup(f"{SEGMENT_PREFIX}_full", RULED_IDS)

    def test_3_ruled_set_minus_refused(self):
        if not self.refused or not self.accepted:
            self.skipTest(
                "the reduced set needs both refused and accepted single ids "
                f"from this run (refused {self.refused}, accepted {self.accepted})"
            )
        self._lookup(f"{SEGMENT_PREFIX}_reduced", self.accepted)
