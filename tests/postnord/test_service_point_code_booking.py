"""PostNord service point code resolution tests.

``options.postnord_service_point_code`` books a MyPack Collect (19) shipment
to a chosen point by id alone: the request builder refuses a code beside the
six explicit detail options or on another service and stashes the resolution
spec on its ctx, and the proxy resolves the code through the nearest lookup
into the six options, re-running the pure builder so the wire request equals
the six-option form. A code outside the ten-nearest window, or a failed
lookup, surfaces as a message with no booking request to PostNord.
"""

import typing
import unittest
import urllib.parse
from unittest.mock import patch

import karrio.sdk as karrio
import karrio.lib as lib
import karrio.core.models as models

import karrio.providers.postnord.service_points as service_points

from .fixture import gateway


SERVICE_POINT_CODE = "588462"
# The matched point's delivery address, distinct from its visiting address so
# the synthesis source stays pinned: the EDI/label address is the delivery one.
NearestPointsResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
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
        "visitingAddress": {
          "countryCode": "SE",
          "city": "VISBY",
          "streetName": "Other Street",
          "postalCode": "99999"
        },
        "coordinates": [],
        "type": {"typeId": 25, "typeName": "Servicepoint"}
      },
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
        "coordinates": [],
        "type": {"typeId": 2, "typeName": "Parcel Box Location"}
      }
    ]
  }
}"""

# A window without the target code: two candidates land in the fault message.
WindowWithoutMatchResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "1003369",
        "name": "ICA Supermarket City",
        "deliveryAddress": {
          "countryCode": "SE",
          "city": "STOCKHOLM",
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

# The target id with an incomplete delivery address: no city, so the point
# cannot be synthesized and is treated as not found.
IncompletePointResponse = """{
  "servicePointInformationResponse": {
    "servicePoints": [
      {
        "servicePointId": "588462",
        "name": "Hemköp Sjövikshallen",
        "deliveryAddress": {
          "countryCode": "SE",
          "streetName": "Sjövikstorget",
          "streetNumber": "17",
          "postalCode": "11758"
        }
      }
    ]
  }
}"""

# The API-gateway envelope a key unauthorized for the Service Points product
# answers with (each PostNord API is separately authorized).
LookupForbiddenResponse = (
    '{"error": {"status_code": 403, "error_type": "Forbidden", '
    '"message": "Invalid API Key"}}'
)

# test_service_point_booking.py's BASE_SHIPMENT_PAYLOAD retargeted to MyPack
# Collect (19): the only service the code resolves on, which requires a
# consignee notification, so sms_notification books A3 beside the resolution.
BASE_SHIPMENT_PAYLOAD = {
    "shipper": {
        "address_line1": "Sandhamnsgatan 61",
        "city": "Stockholm",
        "postal_code": "11528",
        "country_code": "SE",
        "state_code": "Stockholm",
        "person_name": "John Sender",
        "company_name": "ACME Sender AB",
        "phone_number": "+46701234567",
        "email": "sender@example.com",
    },
    "recipient": {
        "address_line1": "Terminalvagen 24",
        "city": "Solna",
        "postal_code": "17173",
        "country_code": "SE",
        "state_code": "Stockholm",
        "person_name": "Jane Receiver",
        "company_name": "Receiver Co",
        "phone_number": "+46709876543",
        "email": "receiver@example.com",
    },
    "parcels": [
        {
            "weight": 1.5,
            "width": 20.0,
            "height": 10.0,
            "length": 30.0,
            "weight_unit": "KG",
            "dimension_unit": "CM",
            "packaging_type": "small_box",
        }
    ],
    "service": "postnord_mypack_collect",
    "reference": "ORDER-7788",
}

CODE_OPTIONS = {
    "postnord_service_point_code": f"  {SERVICE_POINT_CODE}  ",
    "sms_notification": True,
}

# The explicit form the resolution must reproduce: the six options mapped
# from the matched point's delivery address, from
# test_service_point_booking.py's SERVICE_POINT_OPTIONS.
SIX_OPTION_DETAILS = {
    "postnord_service_point_id": SERVICE_POINT_CODE,
    "postnord_service_point_name": "Hemköp Sjövikshallen",
    "postnord_service_point_street": "Sjövikstorget 17",
    "postnord_service_point_city": "STOCKHOLM",
    "postnord_service_point_postal_code": "11758",
    "postnord_service_point_country_code": "SE",
}


def shipment_request(options: dict) -> models.ShipmentRequest:
    return models.ShipmentRequest(**{**BASE_SHIPMENT_PAYLOAD, "options": options})


def booking_shipment(payload: dict) -> dict:
    """The serialized booking body minus the always-fresh messageDate."""
    request = gateway.mapper.create_shipment_request(
        models.ShipmentRequest(**payload)
    )
    shipment = typing.cast(
        typing.Dict[str, typing.Any], lib.to_dict(request.serialize())
    )["shipment"][0]
    return {key: value for key, value in shipment.items() if key != "messageDate"}


class TestPostNordServicePointCodeRequest(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def test_create_shipment_request_with_code_option(self):
        request = gateway.mapper.create_shipment_request(
            shipment_request(CODE_OPTIONS)
        )
        body = typing.cast(
            typing.Dict[str, typing.Any], lib.to_dict(request.serialize())
        )["shipment"][0]
        # The resolution spec rides the ctx, stripped; the request itself has
        # no deliveryParty yet and the code's wire name is inert.
        self.assertEqual(
            request.ctx["service_point_resolution"]["code"], SERVICE_POINT_CODE
        )
        self.assertNotIn("deliveryParty", body["parties"])
        self.assertEqual(body["service"]["additionalServiceCode"], ["A3"])

    def test_create_shipment_request_code_conflicts_with_details(self):
        # Both keys are named: no value-equality exemption, no lookup.
        options = {
            **CODE_OPTIONS,
            "postnord_service_point_id": SERVICE_POINT_CODE,
            "postnord_service_point_city": "STOCKHOLM",
        }
        with patch("karrio.mappers.postnord.proxy.lib.request") as mock:
            mock.return_value = "{}"
            shipment, messages = (
                karrio.Shipment.create(shipment_request(options))
                .from_(gateway)
                .parse()
            )
            mock.assert_not_called()
        self.assertIsNone(shipment)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_FIELD_ERROR")
        self.assertEqual(
            set(messages[0].details),
            {
                "options.postnord_service_point_code",
                "options.postnord_service_point_id",
                "options.postnord_service_point_city",
            },
        )

    def test_create_shipment_request_code_wrong_service(self):
        payload = {
            **BASE_SHIPMENT_PAYLOAD,
            "service": "postnord_parcel",
            "options": {"postnord_service_point_code": SERVICE_POINT_CODE},
        }
        with patch("karrio.mappers.postnord.proxy.lib.request") as mock:
            mock.return_value = "{}"
            shipment, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )
            mock.assert_not_called()
        self.assertIsNone(shipment)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_FIELD_ERROR")
        self.assertEqual(set(messages[0].details), {"options.postnord_service_point_code"})
        self.assertIn("19", messages[0].details["options.postnord_service_point_code"])

    def test_create_shipment_request_code_unmapped_recipient_country(self):
        # A recipient country without a confirmed lookup typeId set refuses at
        # build time, naming the option and the country; no lookup is sent.
        payload = {
            **BASE_SHIPMENT_PAYLOAD,
            "recipient": {**BASE_SHIPMENT_PAYLOAD["recipient"], "country_code": "DE"},
            "options": CODE_OPTIONS,
        }
        with patch("karrio.mappers.postnord.proxy.lib.request") as mock:
            mock.return_value = "{}"
            shipment, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )
            mock.assert_not_called()
        self.assertIsNone(shipment)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SHIPPING_SDK_FIELD_ERROR")
        self.assertEqual(set(messages[0].details), {"options.postnord_service_point_code"})
        self.assertIn("DE", messages[0].details["options.postnord_service_point_code"])

    def test_resolution_lookup_carries_the_recipient_countrys_type_ids(self):
        # The sets PostNord's test mode accepted per country with pickup
        # points (tests/postnord/fixtures/sandbox/p9-type-id-*.response.json).
        expected = {"SE": "25,54,2", "DK": "6,44,2", "FI": "38,2", "NO": "37,2"}
        for country, type_ids in expected.items():
            with self.subTest(country=country):
                request = service_points.service_point_resolution_request(
                    models.Address(
                        country_code=country,
                        postal_code="12345",
                        city="City",
                        address_line1="Street 1",
                    ),
                    typing.cast(typing.Any, gateway.settings),
                )
                query = typing.cast(
                    typing.Dict[str, typing.Any], request.serialize()
                )
                self.assertEqual(query["countryCode"], country)
                self.assertEqual(query["typeId"], type_ids)


class TestPostNordServicePointCodeResolution(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def resolve(self, lookup_response, options=CODE_OPTIONS):
        with patch("karrio.mappers.postnord.proxy.lib.request") as mock:
            mock.side_effect = [lookup_response, "{}"]
            shipment, messages = (
                karrio.Shipment.create(shipment_request(dict(options)))
                .from_(gateway)
                .parse()
            )
            return shipment, messages, mock

    def test_create_shipment_resolves_code(self):
        shipment, messages, mock = self.resolve(NearestPointsResponse)
        self.assertFalse(messages)
        # The placeholder booking response allocates no ids, so the parsed
        # shipment is None; this test pins the wire traffic, not the parse.
        self.assertIsNone(shipment)
        self.assertEqual(mock.call_count, 2)

        lookup_call, booking_call = mock.call_args_list
        self.assertEqual(lookup_call.kwargs["method"], "GET")
        query = urllib.parse.parse_qs(
            urllib.parse.urlsplit(lookup_call.kwargs["url"]).query
        )
        self.assertEqual(
            urllib.parse.urlsplit(lookup_call.kwargs["url"]).path,
            "/rest/businesslocation/v5/servicepoints/nearest/byaddress",
        )
        self.assertEqual(
            query,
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

        # The rebuilt booking request equals the six-option wire form: the
        # matched point's delivery address as deliveryParty (partyIdType
        # "156"), A7 appended after the explicit A3.
        self.assertEqual(booking_call.kwargs["method"], "POST")
        booking_body = typing.cast(
            typing.Dict[str, typing.Any], lib.to_dict(booking_call.kwargs["data"])
        )["shipment"][0]
        sent = {
            key: value for key, value in booking_body.items() if key != "messageDate"
        }
        self.assertEqual(
            sent, booking_shipment({**BASE_SHIPMENT_PAYLOAD, "options": {"sms_notification": True, **SIX_OPTION_DETAILS}})
        )

    def test_create_shipment_code_not_in_window(self):
        shipment, messages, mock = self.resolve(WindowWithoutMatchResponse)
        self.assertIsNone(shipment)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(mock.call_args_list[0].kwargs["method"], "GET")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].code, "SERVICE_POINT_CODE_NOT_FOUND")
        self.assertIn("1003369", messages[0].message)
        self.assertIn("1003370", messages[0].message)

    def test_create_shipment_matched_point_missing_address_member(self):
        # A matched id without a complete delivery address is treated as
        # not found: the synthesis refuses partial party data.
        shipment, messages, mock = self.resolve(IncompletePointResponse)
        self.assertIsNone(shipment)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(messages[0].code, "SERVICE_POINT_CODE_NOT_FOUND")

    def test_create_shipment_lookup_auth_failure(self):
        shipment, messages, mock = self.resolve(LookupForbiddenResponse)
        self.assertIsNone(shipment)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(mock.call_args_list[0].kwargs["method"], "GET")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].level, "error")
        self.assertIn("not authorized", messages[0].message)


if __name__ == "__main__":
    unittest.main()
