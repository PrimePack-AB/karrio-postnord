"""Sandbox segment ``p10_service_point_auto_select``: an auto-selected MyPack Collect booking.

``options.postnord_service_point_auto_select`` books a MyPack Collect (19)
shipment that names no point to the complete point with the smallest
reported distance in the nearest lookup the code resolution runs, and
reports it as ``meta.service_point``. P10 fired once, on 2026-12-11, under
the earlier first-point rule; its recorded window is in ascending distance,
so both rules choose the same point.
This segment first runs that lookup directly for the Göteborg recipient (one
budget-free GET, captured under its own stem) to know which point the
connector must choose, then books one domestic Stockholm to Göteborg MyPack
Collect shipment with the option set and no code. The booking reserves one
from the budget and fires once, never retrying a rejection.
"""

import base64
import json
import pathlib
import unittest

import karrio.core.models as models
import karrio.lib as lib
import karrio.sdk as karrio
import karrio.providers.postnord.service_points as service_points

from . import harness, payloads

SEGMENT = "p10_service_point_auto_select"
REFERENCE = "P10-AUTO-SELECT"


def shipment_request() -> models.ShipmentRequest:
    return models.ShipmentRequest(
        **{
            "shipper": payloads.SHIPPER,
            "recipient": payloads.GOTHENBURG,
            "parcels": [payloads.PARCEL],
            "service": "postnord_mypack_collect",
            "reference": REFERENCE,
            "options": {
                "postnord_service_point_auto_select": True,
                "sms_notification": True,
            },
        }
    )


def captured_booking_request(capture_dir: pathlib.Path) -> dict:
    """The segment's captured booking request: the labels-path POST."""
    for path in sorted(capture_dir.glob(f"*-{SEGMENT}.request.json")):
        captured = json.loads(path.read_text())
        if "/rest/shipment/v3/edi/labels/" in str(captured.get("url") or ""):
            return captured
    raise AssertionError(f"no booking request captured under {capture_dir}")


def nearest_complete_point(gateway) -> dict:
    """The point the connector must choose, through the same lookup query."""
    request = service_points.service_point_resolution_request(
        lib.to_object(models.Address, payloads.GOTHENBURG), gateway.settings
    )
    points, messages = service_points.parse_service_points_response(
        gateway.proxy.find_service_points(request), gateway.settings
    )
    assert not messages, f"the nearest lookup failed: {lib.to_dict(messages)}"
    point = service_points.nearest_complete_service_point(points)
    assert point is not None, "the nearest lookup returned no complete point"
    return point


class TestSandboxP10ServicePointAutoSelect(unittest.TestCase):
    session: harness.Session

    @classmethod
    def setUpClass(cls):
        cls.session = harness.require_segment(SEGMENT)

    def test_1_auto_selected_booking(self):
        self.maxDiff = None
        gateway = self.session.gateway()

        expected = nearest_complete_point(gateway)
        self.session.capture_gateway_calls(gateway, f"{SEGMENT}_nearest")

        mapped = gateway.mapper.create_shipment_request(shipment_request())
        assert mapped.ctx.get("service_point_auto_select") is not None, (
            "the mapped request did not ask for auto-select; not firing"
        )
        harness.require_booking(self, self.session)
        harness.require_fire(self, self.session, SEGMENT)

        shipment, messages = (
            karrio.Shipment.create(shipment_request()).from_(gateway).parse()
        )

        bodies = self.session.capture_gateway_calls(gateway, SEGMENT)
        meta = (shipment.meta or {}) if shipment else {}
        self.session.write_result(
            SEGMENT,
            dict(
                service="postnord_mypack_collect",
                expected_service_point_id=str(expected["id"]),
                karrio=dict(
                    tracking_number=shipment.tracking_number if shipment else None,
                    booking_id=meta.get("booking_id"),
                    service_point=meta.get("service_point"),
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

        # One nearest GET, then the booking POST whose captured request
        # carries the nearest point of the direct lookup as the deliveryParty.
        self.assertEqual(len(bodies), 2, "expected the lookup GET and the booking")
        booking = captured_booking_request(self.session.capture_dir)["data"][
            "shipment"
        ][0]
        party = booking["parties"]["deliveryParty"]
        self.assertEqual(party["partyIdentification"]["partyIdType"], "156")
        self.assertEqual(party["partyIdentification"]["partyId"], str(expected["id"]))
        self.assertIn("A7", booking["service"]["additionalServiceCode"])

        assert shipment is not None, lib.to_dict(messages)
        self.assertEqual(meta["service_point"]["id"], str(expected["id"]))
        self.assertTrue(meta["service_point"]["auto_selected"])
