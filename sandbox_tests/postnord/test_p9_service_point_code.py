"""Sandbox segment ``p9_service_point_code``: a code-resolved MyPack Collect booking.

``options.postnord_service_point_code`` resolves a chosen service point at
booking time: the connector runs the Service Points v5 nearest lookup
anchored on the recipient address (one budget-free GET), matches the code
against the ten-nearest window, and books through the six synthesized detail
options as a ``deliveryParty`` with ``partyIdType`` ``"156"`` and A7
appended. This segment books one domestic Stockholm to Göteborg MyPack
Collect (19) shipment whose code is the nearest point to the recipient,
taken from the same lookup the connector will run, so the resolution must
match. The nearest GET spends no booking budget; the booking itself reserves
one and fires once, never retrying a rejection.
"""

import base64
import json
import pathlib
import typing
import unittest

import karrio.core.models as models
import karrio.lib as lib
import karrio.sdk as karrio
import karrio.providers.postnord.service_points as service_points

from . import harness, payloads

SEGMENT = "p9_service_point_code"
REFERENCE = "P9-CODE-RESOLVED"


def shipment_request(code: str) -> models.ShipmentRequest:
    return models.ShipmentRequest(
        **{
            "shipper": payloads.SHIPPER,
            "recipient": payloads.GOTHENBURG,
            "parcels": [payloads.PARCEL],
            "service": "postnord_mypack_collect",
            "reference": REFERENCE,
            "options": {
                "postnord_service_point_code": code,
                "sms_notification": True,
            },
        }
    )


def mapped_spec(gateway, code: str) -> typing.Optional[dict]:
    """The mapped request's resolution spec, or None when building refused."""
    request = gateway.mapper.create_shipment_request(shipment_request(code))
    return request.ctx.get("service_point_resolution")


def captured_booking_request(capture_dir: pathlib.Path) -> dict:
    """The segment's captured booking request: the labels-path POST."""
    for path in sorted(capture_dir.glob(f"*-{SEGMENT}.request.json")):
        captured = json.loads(path.read_text())
        if "/rest/shipment/v3/edi/labels/" in str(captured.get("url") or ""):
            return captured
    raise AssertionError(f"no booking request captured under {capture_dir}")


def nearest_point_id(gateway) -> str:
    """The nearest point id to the recipient, through the connector's lookup.

    The same ruled query the booking resolution runs (ten nearest,
    optionalservicepoint context, the checkout type set), spent as one
    budget-free GET so the segment needs no externally sourced point id.
    """
    request = service_points.service_point_resolution_request(
        lib.to_object(models.Address, payloads.GOTHENBURG), gateway.settings
    )
    points, messages = service_points.parse_service_points_response(
        gateway.proxy.find_service_points(request), gateway.settings
    )
    assert not messages, f"the nearest lookup failed: {lib.to_dict(messages)}"
    assert points, "the nearest lookup returned no service points"
    return str(points[0]["id"])


class TestSandboxP9ServicePointCode(unittest.TestCase):
    session: harness.Session

    @classmethod
    def setUpClass(cls):
        cls.session = harness.require_segment(SEGMENT)

    def test_1_code_resolved_booking(self):
        self.maxDiff = None
        gateway = self.session.gateway()

        # The pre-lookup anchors the segment on a real in-window code; its
        # GET is captured under its own stem and books nothing.
        code = nearest_point_id(gateway)
        self.session.capture_gateway_calls(gateway, f"{SEGMENT}_nearest")

        spec = mapped_spec(gateway, code)
        assert spec is not None, "the mapped request refused the code; not firing"
        self.assertEqual(spec["code"], code)
        harness.require_booking(self, self.session)
        harness.require_fire(self, self.session, SEGMENT)

        shipment, messages = (
            karrio.Shipment.create(shipment_request(code)).from_(gateway).parse()
        )

        bodies = self.session.capture_gateway_calls(gateway, SEGMENT)
        meta = (shipment.meta or {}) if shipment else {}
        self.session.write_result(
            SEGMENT,
            dict(
                service="postnord_mypack_collect",
                service_point_code=code,
                karrio=dict(
                    tracking_number=shipment.tracking_number if shipment else None,
                    booking_id=meta.get("booking_id"),
                    printout_composition=meta.get("printout_composition"),
                    label_type=shipment.label_type if shipment else None,
                    label_bytes=(
                        len(base64.b64decode(shipment.docs.label))
                        if shipment and shipment.docs.label
                        else 0
                    ),
                    messages=lib.to_dict(messages),
                ),
                calls_captured=len(bodies),
            ),
        )
        self.session.log_booking(
            SEGMENT,
            self.id(),
            tracking_number=shipment.tracking_number if shipment else None,
            booking_id=meta.get("booking_id"),
            print_id=harness.find_print_id(bodies[-1]) if bodies else None,
        )

        # The resolution ran implicitly: one nearest GET, then the booking
        # POST whose captured request carries the matched point as the
        # deliveryParty.
        self.assertEqual(len(bodies), 2, "expected the lookup GET and the booking")
        booking = captured_booking_request(self.session.capture_dir)["data"][
            "shipment"
        ][0]
        party = booking["parties"]["deliveryParty"]
        self.assertEqual(party["partyIdentification"]["partyIdType"], "156")
        self.assertEqual(party["partyIdentification"]["partyId"], code)
        self.assertIn("A7", booking["service"]["additionalServiceCode"])
