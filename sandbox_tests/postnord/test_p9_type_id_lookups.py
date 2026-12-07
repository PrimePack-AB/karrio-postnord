"""Sandbox segments ``p9_type_id_*``: the resolution lookup per typeId, lookups only.

The first P9 run was refused before booking: the booking-time nearest
lookup ``postnord_service_point_code`` ran (then the single
``SERVICE_POINT_CODE_TYPE_IDS`` set ``RULED_IDS``, the swagger's
recommended optionalservicepoint set) answered
``invalidTypeId`` "Invalid typeId: 4 for countryCode: SE". These segments
send the same Service Points v5 nearest byaddress GET (ten nearest,
context optionalservicepoint) with the typeId filter varied: each ruled id
alone, the full ruled set, and the ruled set minus every id refused alone.
The ``p9_type_id_*`` segments anchor on the Göteborg recipient the P9
booking uses; the ``p9_type_id_dk_*``, ``p9_type_id_fi_*``, and
``p9_type_id_no_*`` segments repeat the round from a Copenhagen, a
Helsinki, and an Oslo address, to see which ids the lookup accepts per
country. Each lookup
is its own one-shot segment; none books, so none draws on the booking
budget. A reduced set fires only when at least one id was refused alone in
the same run and some were accepted; otherwise it skips without burning
its marker.
"""

import typing
import unittest

import karrio.core.models as models
import karrio.lib as lib
import karrio.providers.postnord.service_points as service_points
import karrio.providers.postnord.units as provider_units

from . import harness, payloads

SEGMENT_PREFIX = "p9_type_id"
DK_PREFIX = f"{SEGMENT_PREFIX}_dk"
FI_PREFIX = f"{SEGMENT_PREFIX}_fi"
NO_PREFIX = f"{SEGMENT_PREFIX}_no"
RULED_IDS: typing.Tuple[str, ...] = (
    "4", "6", "24", "25", "37", "38", "44", "46", "54", "61", "2"
)
COPENHAGEN = {
    "address_line1": "Vesterbrogade 10",
    "city": "København V",
    "postal_code": "1620",
    "country_code": "DK",
    "person_name": "Test Receiver",
    "company_name": "Receiver ApS",
    "phone_number": "+4520123456",
    "email": "receiver@example.com",
}
HELSINKI = {
    "address_line1": "Mannerheimintie 10",
    "city": "Helsinki",
    "postal_code": "00100",
    "country_code": "FI",
    "person_name": "Test Receiver",
    "company_name": "Receiver Oy",
    "phone_number": "+358401234567",
    "email": "receiver@example.com",
}
OSLO = {
    "address_line1": "Karl Johans gate 10",
    "city": "Oslo",
    "postal_code": "0154",
    "country_code": "NO",
    "person_name": "Test Receiver",
    "company_name": "Receiver AS",
    "phone_number": "+4791234567",
    "email": "receiver@example.com",
}


def lookup(gateway, recipient: dict, type_ids: typing.Sequence[str]):
    """The connector's nearest byaddress GET with the typeId filter replaced.

    Every other parameter is the booking-time resolution query's
    (``service_point_resolution_request``): the recipient's country, postal
    code, city, and street, the ten-nearest window, and the context.
    """
    address = models.Address(**recipient)
    request = service_points.service_points_request(
        dict(
            country_code=address.country_code,
            postal_code=address.postal_code,
            city=address.city,
            street_name=address.address_line1,
            number_of_points=provider_units.SERVICE_POINT_CODE_WINDOW_SIZE,
            type_id=",".join(type_ids),
            context=provider_units.SERVICE_POINT_CODE_CONTEXT,
        ),
        gateway.settings,
    )
    response = gateway.proxy.find_service_points(request)
    _, messages = service_points.parse_service_points_response(
        response, gateway.settings
    )
    return messages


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
    verdicts: typing.Dict[str, typing.Dict[str, bool]] = {}

    @classmethod
    def setUpClass(cls):
        cls.session = harness.require_segment(SEGMENT_PREFIX)

    def _lookup(
        self, segment: str, recipient: dict, type_ids: typing.Sequence[str]
    ) -> dict:
        harness.require_fire(self, self.session, segment)
        gateway = self.session.gateway()
        messages = lookup(gateway, recipient, type_ids)
        bodies = self.session.capture_gateway_calls(gateway, segment)
        result = dict(
            type_ids=list(type_ids),
            messages=lib.to_dict(messages),
            calls_captured=len(bodies),
            **outcome(bodies[-1] if bodies else None),
        )
        self.session.write_result(segment, result)
        return result

    def _each_id_alone(self, prefix: str, recipient: dict) -> None:
        verdicts = self.verdicts.setdefault(prefix, {})
        for type_id in RULED_IDS:
            with self.subTest(type_id=type_id):
                result = self._lookup(f"{prefix}_{type_id}", recipient, [type_id])
                verdicts[type_id] = not (result["messages"] or result["faults"])

    def _ruled_set_minus_refused(self, prefix: str, recipient: dict) -> None:
        verdicts = self.verdicts.get(prefix, {})
        accepted = [type_id for type_id in RULED_IDS if verdicts.get(type_id)]
        refused = [type_id for type_id in RULED_IDS if verdicts.get(type_id) is False]
        if not refused or not accepted:
            self.skipTest(
                "the reduced set needs both refused and accepted single ids "
                f"from this run (refused {refused}, accepted {accepted})"
            )
        self._lookup(f"{prefix}_reduced", recipient, accepted)

    def test_1_each_id_alone(self):
        self._each_id_alone(SEGMENT_PREFIX, payloads.GOTHENBURG)

    def test_2_full_ruled_set(self):
        self._lookup(f"{SEGMENT_PREFIX}_full", payloads.GOTHENBURG, RULED_IDS)

    def test_3_ruled_set_minus_refused(self):
        self._ruled_set_minus_refused(SEGMENT_PREFIX, payloads.GOTHENBURG)

    def test_4_dk_each_id_alone(self):
        self._each_id_alone(DK_PREFIX, COPENHAGEN)

    def test_5_dk_full_ruled_set(self):
        self._lookup(f"{DK_PREFIX}_full", COPENHAGEN, RULED_IDS)

    def test_6_dk_ruled_set_minus_refused(self):
        self._ruled_set_minus_refused(DK_PREFIX, COPENHAGEN)

    def test_7_fi_each_id_alone(self):
        self._each_id_alone(FI_PREFIX, HELSINKI)

    def test_8_fi_full_ruled_set(self):
        self._lookup(f"{FI_PREFIX}_full", HELSINKI, RULED_IDS)

    def test_9_fi_ruled_set_minus_refused(self):
        self._ruled_set_minus_refused(FI_PREFIX, HELSINKI)

    def test_a_no_each_id_alone(self):
        self._each_id_alone(NO_PREFIX, OSLO)

    def test_b_no_full_ruled_set(self):
        self._lookup(f"{NO_PREFIX}_full", OSLO, RULED_IDS)

    def test_c_no_ruled_set_minus_refused(self):
        self._ruled_set_minus_refused(NO_PREFIX, OSLO)
