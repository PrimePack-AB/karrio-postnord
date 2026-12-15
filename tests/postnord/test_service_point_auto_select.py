"""PostNord service point auto-select tests.

``options.postnord_service_point_auto_select`` books a MyPack Collect (19)
shipment that names no point to the complete point with the smallest
reported distance in the same nearest lookup the code resolution runs, and
reports it as ``meta.service_point``. A supplied code or explicit point wins over it; an
empty window fails with ``SERVICE_POINT_NOT_FOUND`` naming the searched
address; a failed lookup request fails as a transport error the SDK reports
as an internal error; neither books.
"""

import json
import pathlib
import socket
import typing
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

import karrio.sdk as karrio
import karrio.lib as lib
import karrio.core.models as models
import karrio.core.utils.helpers as helpers

import karrio.providers.postnord.service_points as provider_service_points
import karrio.providers.postnord.units as provider_units
import karrio.providers.postnord.utils as provider_utils

from .fixture import gateway
from .test_service_point_code_booking import (
    BASE_SHIPMENT_PAYLOAD,
    NearestPointsResponse,
    booking_shipment,
)


# The nearest point is a parcel locker (typeId 54) ahead of an agent; lockers
# are booked like any other point.
LockerFirstResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "760011",
        "name": "PostNord Parcel Locker Solna Centrum",
        "routeDistance": 120,
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "SOLNA",
          "streetName": "Solna Torg",
          "streetNumber": "3",
          "postalCode": "17145"
        },
        "type": {"typeId": 54, "typeName": "Parcel locker"}
      },
      {
        "servicePointId": "588462",
        "name": "Hemköp Sjövikshallen",
        "routeDistance": 412,
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "STOCKHOLM",
          "streetName": "Sjövikstorget",
          "streetNumber": "17",
          "postalCode": "11758"
        },
        "type": {"typeId": 25, "typeName": "Servicepoint"}
      }
    ]
  }
}"""

# The first point lacks a delivery city, so it cannot be booked; the second
# is the first complete point.
IncompleteFirstResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "1003369",
        "name": "ICA Supermarket City",
        "deliveryAddress": {
          "countryCode": "SE",
          "streetName": "Kungsgatan",
          "streetNumber": "12",
          "postalCode": "11135"
        }
      },
      {
        "servicePointId": "1003370",
        "name": "Pressbyran Central",
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "STOCKHOLM",
          "streetName": "Klarabergsviadukten",
          "streetNumber": "70",
          "postalCode": "11164"
        }
      }
    ]
  }
}"""

# The carrier's order is not the distance order: the farther point comes first.
UnorderedResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "1003370",
        "name": "Pressbyran Central",
        "routeDistance": 850,
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "STOCKHOLM",
          "streetName": "Klarabergsviadukten",
          "streetNumber": "70",
          "postalCode": "11164"
        },
        "type": {"typeId": 25, "typeName": "Servicepoint"}
      },
      {
        "servicePointId": "588462",
        "name": "Hemköp Sjövikshallen",
        "routeDistance": 412,
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "STOCKHOLM",
          "streetName": "Sjövikstorget",
          "streetNumber": "17",
          "postalCode": "11758"
        },
        "type": {"typeId": 25, "typeName": "Servicepoint"}
      }
    ]
  }
}"""

EmptyWindowResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": []
  }
}"""

OnlyIncompleteResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "1003369",
        "name": "ICA Supermarket City",
        "deliveryAddress": {
          "countryCode": "SE",
          "streetName": "Kungsgatan",
          "postalCode": "11135"
        }
      }
    ]
  }
}"""

# Test mode answers a search with nothing in the window as an HTTP 400
# compositeFault API-400 "No service points found"
# (tests/postnord/fixtures/sandbox/p9-type-id-dk-4.response.json).
NoServicePointsFaultResponse = """{
  "servicePointInformationResponse": {
    "compositeFault": {
      "faults": [
        {"faultCode": "API-400", "explanationText": "No service points found"}
      ]
    }
  }
}"""

LookupForbiddenResponse = (
    '{"error": {"status_code": 403, "error_type": "Forbidden", '
    '"message": "Invalid API Key"}}'
)

# test_shipment.py's ShipmentResponse: a booking that parses to a shipment.
BookingResponse = """{
  "bookingResponse": {
    "bookingId": "BOOK-123",
    "idInformation": [{
      "status": "OK",
      "ids": [
        {"idType": "itemId", "value": "00373500454541020957", "printId": "P1"},
        {"idType": "shipmentId", "value": "SHIP-0001", "printId": "P2"}
      ],
      "urls": [
        {"type": "TRACKING", "url": "https://tracking.postnord.com/se/?id=00373500454541020957"}
      ],
      "errorResponse": null
    }]
  },
  "labelPrintout": [{
    "printout": {"type": "LABEL", "labelFormat": "PDF", "encoding": "base64", "data": "JVBERi0xLjQK"}
  }]
}"""

AUTO_SELECT_OPTIONS = {
    "postnord_service_point_auto_select": True,
    "sms_notification": True,
}

FIRST_POINT_DETAILS = {
    "postnord_service_point_id": "588462",
    "postnord_service_point_name": "Hemköp Sjövikshallen",
    "postnord_service_point_street": "Sjövikstorget 17",
    "postnord_service_point_city": "STOCKHOLM",
    "postnord_service_point_postal_code": "11758",
    "postnord_service_point_country_code": "SE",
}

FIRST_POINT_META = {
    "id": "588462",
    "name": "Hemköp Sjövikshallen",
    "street": "Sjövikstorget 17",
    "postal_code": "11758",
    "city": "STOCKHOLM",
    "country_code": "SE",
    "auto_selected": True,
}


def shipment_request(options: dict, **overrides) -> models.ShipmentRequest:
    return models.ShipmentRequest(
        **{**BASE_SHIPMENT_PAYLOAD, **overrides, "options": options}
    )


def create(request: models.ShipmentRequest, responses: list):
    with patch("karrio.mappers.postnord.proxy.lib.request") as mock:
        mock.side_effect = responses
        shipment, messages = karrio.Shipment.create(request).from_(gateway).parse()
        return shipment, messages, mock


def sent_booking(call) -> dict:
    body = typing.cast(
        typing.Dict[str, typing.Any], lib.to_dict(call.kwargs["data"])
    )["shipment"][0]
    return {key: value for key, value in body.items() if key != "messageDate"}


def explicit_booking(details: dict) -> dict:
    return booking_shipment(
        {
            **BASE_SHIPMENT_PAYLOAD,
            "options": {"sms_notification": True, **details},
        }
    )


class TestPostNordServicePointAutoSelectOption(unittest.TestCase):
    def test_option_is_a_pudo_boolean_off_by_default(self):
        option = provider_units.ShippingOption.postnord_service_point_auto_select
        self.assertIs(option.value.type, bool)
        self.assertEqual((option.value.meta or {}).get("category"), "PUDO")

        options = lib.to_shipping_options(
            {}, initializer=provider_units.shipping_options_initializer
        )
        self.assertFalse(options.postnord_service_point_auto_select.state)

    def test_option_is_not_an_additional_service_code(self):
        request = gateway.mapper.create_shipment_request(
            shipment_request(AUTO_SELECT_OPTIONS)
        )
        body = typing.cast(
            typing.Dict[str, typing.Any], lib.to_dict(request.serialize())
        )["shipment"][0]
        self.assertNotIn("deliveryParty", body["parties"])
        self.assertEqual(body["service"]["additionalServiceCode"], ["A3"])


class TestPostNordServicePointAutoSelect(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def test_books_the_first_point_of_the_nearest_lookup(self):
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS),
            [NearestPointsResponse, BookingResponse],
        )
        self.assertEqual(messages, [])
        self.assertEqual(mock.call_count, 2)

        lookup_call, booking_call = mock.call_args_list
        url = urllib.parse.urlsplit(lookup_call.kwargs["url"])
        self.assertEqual(lookup_call.kwargs["method"], "GET")
        self.assertEqual(
            url.path, "/rest/businesslocation/v5/servicepoints/nearest/byaddress"
        )
        self.assertEqual(
            urllib.parse.parse_qs(url.query),
            {
                "apikey": ["TEST_API_KEY"],
                "returnType": ["json"],
                "countryCode": ["SE"],
                "postalCode": ["17173"],
                "city": ["Solna"],
                "streetName": ["Terminalvagen 24"],
                "numberOfServicePoints": ["10"],
                "context": ["optionalservicepoint"],
                "typeId": ["25,54,2"],
            },
        )

        # The booking equals the explicit six-option form of the first point:
        # deliveryParty with partyIdType 156 and A7 after the explicit A3.
        self.assertEqual(booking_call.kwargs["method"], "POST")
        sent = sent_booking(booking_call)
        self.assertEqual(sent, explicit_booking(FIRST_POINT_DETAILS))
        self.assertEqual(
            sent["parties"]["deliveryParty"]["party"]["nameIdentification"]["name"],
            "Hemköp Sjövikshallen",
        )
        self.assertEqual(sent["service"]["additionalServiceCode"], ["A3", "A7"])

        assert shipment is not None
        self.assertEqual(shipment.meta["service_point"], FIRST_POINT_META)

    def test_books_the_nearest_point_of_an_unordered_window(self):
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS),
            [UnorderedResponse, BookingResponse],
        )
        self.assertEqual(messages, [])
        self.assertEqual(
            sent_booking(mock.call_args_list[1]), explicit_booking(FIRST_POINT_DETAILS)
        )
        assert shipment is not None
        self.assertEqual(shipment.meta["service_point"], FIRST_POINT_META)

    def test_books_a_parcel_locker_when_it_is_nearest(self):
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS),
            [LockerFirstResponse, BookingResponse],
        )
        self.assertEqual(messages, [])
        self.assertEqual(
            sent_booking(mock.call_args_list[1]),
            explicit_booking(
                {
                    "postnord_service_point_id": "760011",
                    "postnord_service_point_name": "PostNord Parcel Locker Solna Centrum",
                    "postnord_service_point_street": "Solna Torg 3",
                    "postnord_service_point_city": "SOLNA",
                    "postnord_service_point_postal_code": "17145",
                    "postnord_service_point_country_code": "SE",
                }
            ),
        )
        assert shipment is not None
        self.assertEqual(shipment.meta["service_point"]["id"], "760011")

    def test_skips_an_incomplete_point(self):
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS),
            [IncompleteFirstResponse, BookingResponse],
        )
        self.assertEqual(messages, [])
        assert shipment is not None
        self.assertEqual(
            shipment.meta["service_point"],
            {
                "id": "1003370",
                "name": "Pressbyran Central",
                "street": "Klarabergsviadukten 70",
                "postal_code": "11164",
                "city": "STOCKHOLM",
                "country_code": "SE",
                "auto_selected": True,
            },
        )

    def test_a_supplied_code_wins(self):
        options = {**AUTO_SELECT_OPTIONS, "postnord_service_point_code": "1003370"}
        shipment, messages, mock = create(
            shipment_request(options), [NearestPointsResponse, BookingResponse]
        )
        self.assertEqual(messages, [])
        self.assertEqual(mock.call_count, 2)
        self.assertEqual(
            sent_booking(mock.call_args_list[1])["parties"]["deliveryParty"]["party"][
                "nameIdentification"
            ]["name"],
            "Pressbyran Central",
        )
        assert shipment is not None
        self.assertNotIn("service_point", shipment.meta)

    def test_an_explicit_point_wins(self):
        options = {**AUTO_SELECT_OPTIONS, **FIRST_POINT_DETAILS}
        shipment, messages, mock = create(shipment_request(options), [BookingResponse])
        self.assertEqual(messages, [])
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(mock.call_args_list[0].kwargs["method"], "POST")
        self.assertEqual(
            sent_booking(mock.call_args_list[0]), explicit_booking(FIRST_POINT_DETAILS)
        )
        assert shipment is not None
        self.assertNotIn("service_point", shipment.meta)

    def test_an_empty_window_fails_naming_the_searched_address(self):
        for response in (
            EmptyWindowResponse,
            OnlyIncompleteResponse,
            NoServicePointsFaultResponse,
        ):
            with self.subTest(response=response[:60]):
                shipment, messages, mock = create(
                    shipment_request(AUTO_SELECT_OPTIONS), [response]
                )
                self.assertIsNone(shipment)
                self.assertEqual(mock.call_count, 1)
                self.assertEqual(mock.call_args_list[0].kwargs["method"], "GET")
                self.assertEqual(len(messages), 1)
                self.assertEqual(messages[0].code, "SERVICE_POINT_NOT_FOUND")
                self.assertEqual(
                    messages[0].message,
                    "options.postnord_service_point_auto_select found no service "
                    "point near Terminalvagen 24, 17173 Solna, SE",
                )
                self.assertEqual(
                    (messages[0].details or {}).get("references"),
                    {
                        "street": "Terminalvagen 24",
                        "postal_code": "17173",
                        "city": "Solna",
                        "country_code": "SE",
                    },
                )

    def test_a_lookup_fault_fails_without_booking(self):
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS), [LookupForbiddenResponse]
        )
        self.assertIsNone(shipment)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(len(messages), 1)
        self.assertIn("not authorized", messages[0].message)

    def test_ignored_on_other_services(self):
        shipment, messages, mock = create(
            shipment_request(
                {"postnord_service_point_auto_select": True},
                service="postnord_parcel",
            ),
            [BookingResponse],
        )
        self.assertEqual(messages, [])
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(mock.call_args_list[0].kwargs["method"], "POST")
        self.assertNotIn("deliveryParty", sent_booking(mock.call_args_list[0])["parties"])
        assert shipment is not None
        self.assertNotIn("service_point", shipment.meta)

    def test_off_makes_no_lookup(self):
        for options in ({"sms_notification": True}, {**AUTO_SELECT_OPTIONS, "postnord_service_point_auto_select": False}):
            with self.subTest(options=options):
                shipment, messages, mock = create(
                    shipment_request(options), [BookingResponse]
                )
                self.assertEqual(messages, [])
                self.assertEqual(mock.call_count, 1)
                self.assertEqual(mock.call_args_list[0].kwargs["method"], "POST")
                self.assertNotIn(
                    "deliveryParty", sent_booking(mock.call_args_list[0])["parties"]
                )
                assert shipment is not None
                self.assertNotIn("service_point", shipment.meta)

    def test_unmapped_recipient_country_refuses_at_build_time(self):
        recipient = {**BASE_SHIPMENT_PAYLOAD["recipient"], "country_code": "DE"}
        shipment, messages, mock = create(
            shipment_request(AUTO_SELECT_OPTIONS, recipient=recipient), []
        )
        mock.assert_not_called()
        self.assertIsNone(shipment)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_FIELD_ERROR")
        self.assertEqual(
            set(messages[0].details), {"options.postnord_service_point_auto_select"}
        )
        self.assertIn("DE", messages[0].details["options.postnord_service_point_auto_select"])


class TestPostNordServicePointAutoSelectTransport(unittest.TestCase):
    """A failed lookup request: one send, no booking, an SDK internal error.

    These drive the SDK's real ``lib.request`` against a failing urlopen, so
    the single send is the SDK's behaviour, not a mock's.
    """

    def run_with_failing_urlopen(self, error: BaseException):
        calls = []

        def failing_urlopen(request, *args, **kwargs):
            calls.append(request)
            raise error

        with patch.object(helpers, "urlopen", failing_urlopen):
            shipment, messages = (
                karrio.Shipment.create(shipment_request(AUTO_SELECT_OPTIONS))
                .from_(gateway)
                .parse()
            )
        return shipment, messages, calls

    def assert_lookup_only(self, calls):
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get_method(), "GET")
        self.assertEqual(
            urllib.parse.urlsplit(calls[0].full_url).path,
            "/rest/businesslocation/v5/servicepoints/nearest/byaddress",
        )

    def test_http_500_fails_as_a_transport_error(self):
        error = urllib.error.HTTPError(
            "https://atapi2.postnord.com/rest/businesslocation/v5/servicepoints/nearest/byaddress",
            500,
            "Internal Server Error",
            None,  # type: ignore[arg-type]
            None,
        )
        shipment, messages, calls = self.run_with_failing_urlopen(error)
        self.assertIsNone(shipment)
        self.assert_lookup_only(calls)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_INTERNAL_ERROR")
        self.assertTrue(
            messages[0].message.startswith("service point lookup failed: HTTP 500: "),
            messages[0].message,
        )

    def test_timeout_fails_as_a_transport_error(self):
        shipment, messages, calls = self.run_with_failing_urlopen(
            socket.timeout("timed out")
        )
        self.assertIsNone(shipment)
        self.assert_lookup_only(calls)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_INTERNAL_ERROR")
        self.assertEqual(messages[0].message, "service point lookup failed: timed out")

    def test_connection_error_fails_as_a_transport_error(self):
        shipment, messages, calls = self.run_with_failing_urlopen(
            urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        )
        self.assertIsNone(shipment)
        self.assert_lookup_only(calls)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_INTERNAL_ERROR")
        self.assertTrue(
            messages[0].message.startswith(
                "service point lookup failed: <urlopen error"
            ),
            messages[0].message,
        )


def point(id: str, distance: typing.Any = None, complete: bool = True) -> dict:
    """A normalized lookup point; ``distance`` is left out when it is None."""
    address = {
        "address_line1": "Gatan 1",
        "postal_code": "11122",
        "country_code": "SE",
        **({"city": "STOCKHOLM"} if complete else {}),
    }
    return {
        "id": id,
        "name": f"Point {id}",
        "address": address,
        **({"distance": distance} if distance is not None else {}),
    }


def chosen(points: typing.List[dict]) -> typing.Optional[str]:
    selected = provider_service_points.nearest_complete_service_point(points)
    return selected["id"] if selected else None


class TestNearestCompleteServicePoint(unittest.TestCase):
    def test_an_unordered_window_yields_the_nearest_point(self):
        self.assertEqual(
            chosen([point("a", 850), point("b", 412), point("c", 1200)]), "b"
        )

    def test_equal_distances_keep_the_carrier_order(self):
        self.assertEqual(
            chosen([point("a", 850), point("b", 412), point("c", 412)]), "b"
        )

    def test_a_point_without_a_distance_sorts_after_one_with_a_distance(self):
        self.assertEqual(chosen([point("a"), point("b", 2500)]), "b")

    def test_an_unparseable_distance_counts_as_missing(self):
        for distance in ({"distance": None}, "far", True, float("nan")):
            with self.subTest(distance=distance):
                self.assertEqual(chosen([point("a", distance), point("b", 900)]), "b")

    def test_a_numeric_distance_string_is_parsed(self):
        self.assertEqual(chosen([point("a", 900), point("b", "412")]), "b")

    def test_without_any_distance_the_first_complete_point_wins(self):
        self.assertEqual(chosen([point("a"), point("b", "far"), point("c")]), "a")

    def test_an_incomplete_point_is_skipped_however_near(self):
        self.assertEqual(
            chosen([point("a", 10, complete=False), point("b", 900)]), "b"
        )

    def test_an_empty_window_yields_no_point(self):
        self.assertIsNone(chosen([]))
        self.assertIsNone(chosen([point("a", 10, complete=False)]))


class TestNearestCompleteServicePointOverTheP10Window(unittest.TestCase):
    """The rule over the window sandbox probe P10 booked from.

    P10 (run 20261211T154814Z, booked under the earlier first-point rule)
    accepted point 233274 as deliveryParty; its lookups are byte-identical to
    p9-type-id-reduced.response.json (docs/notes/sandbox/
    service-point-auto-select-sandbox-probe.md). That window is in ascending
    routeDistance, so the nearest point is the same point P10 booked.
    """

    def test_the_recorded_window_yields_the_booked_point(self):
        fixture = (
            pathlib.Path(__file__).parent
            / "fixtures"
            / "sandbox"
            / "p9-type-id-reduced.response.json"
        )
        body = json.loads(fixture.read_text())["body"]
        points, messages = provider_service_points.parse_service_points_response(
            lib.Deserializable(body, lib.identity),
            typing.cast(provider_utils.Settings, gateway.settings),
        )
        self.assertEqual(messages, [])
        distances = [p["distance"] for p in points]
        self.assertEqual(distances, sorted(distances))
        self.assertEqual(chosen(points), "233274")
        self.assertEqual(points[0]["id"], "233274")
        self.assertEqual(points[0]["distance"], 1192)


if __name__ == "__main__":
    unittest.main()
