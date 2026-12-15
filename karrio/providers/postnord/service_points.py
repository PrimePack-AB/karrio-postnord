"""Karrio PostNord service points (connector-local capability).

PostNord's Service Points v5 API returns nearby pickup locations (agents,
parcel lockers, collect-in-store) for a destination. Karrio has no unified
service-point contract, so this capability is connector-local: the lookup is
reached via ``gateway.proxy.find_service_points`` and parsed into a stable
list of plain dicts (no generated schema), mirroring the transit-time
dict-parsing precedent.
"""

import math
import typing
import karrio.lib as lib
import karrio.core.models as models
import karrio.providers.postnord.error as error
import karrio.providers.postnord.units as provider_units
import karrio.providers.postnord.utils as provider_utils


def service_points_request(
    payload: dict,
    settings: provider_utils.Settings,
) -> lib.Serializable:
    """Build a Service Points v5 query from a lookup payload.

    The chosen endpoint path (``byaddress`` vs ``bycoordinates``) is carried on
    the returned ``Serializable``'s ctx so the proxy can route the GET. Routing
    is by which inputs are present: a ``northing``/``easting`` pair selects the
    coordinate variant; otherwise the address variant is used.
    """
    northing = payload.get("northing")
    easting = payload.get("easting")
    by_coordinates = northing is not None and easting is not None

    path = (
        "/rest/businesslocation/v5/servicepoints/nearest/bycoordinates"
        if by_coordinates
        else "/rest/businesslocation/v5/servicepoints/nearest/byaddress"
    )

    params = {
        "returnType": "json",
        "countryCode": payload.get("country_code"),
        "numberOfServicePoints": payload.get("number_of_points"),
        "typeId": payload.get("type_id"),
        "context": payload.get("context"),
        "srId": payload.get("sr_id"),
        **(
            {
                "northing": northing,
                "easting": easting,
            }
            if by_coordinates
            else {
                "postalCode": payload.get("postal_code"),
                "city": payload.get("city"),
                "streetName": payload.get("street_name"),
                "streetNumber": payload.get("street_number"),
            }
        ),
    }

    return lib.Serializable(
        {key: value for key, value in params.items() if value is not None},
        lib.to_dict,
        ctx={"path": path},
    )


def parse_service_points_response(
    _response: lib.Deserializable[dict],
    settings: provider_utils.Settings,
) -> typing.Tuple[typing.List[dict], typing.List[models.Message]]:
    """Parse a Service Points v5 response into normalized point dicts + Messages.

    The response wraps a ``servicePointInformationResponse`` carrying both the
    ``servicePoints`` list and, on failure, a ``compositeFault``; a key not
    authorized for the Service Points product instead gets the API-gateway
    envelope (``{"error": {"status_code": 403, ...}}``) at the top level. Both
    go through the shared error parser. Each point is normalized defensively,
    omitting missing keys via ``lib`` guarded access.
    """
    response = _response.deserialize()
    information = response.get("servicePointInformationResponse") or {}

    points = [
        _normalize_service_point(point)
        for point in (information.get("servicePoints") or [])
    ]
    messages = error.parse_error_response([information, response], settings)

    return points, messages


def service_point_resolution_request(
    recipient, settings: provider_utils.Settings
) -> lib.Serializable:
    """Build the booking-time nearest query for ``postnord_service_point_code``.

    The lookup anchors on the recipient address with the recipient
    country's typeId set (``SERVICE_POINT_CODE_TYPE_IDS``; the booking build
    refuses a country without one, so the lookup is never sent for it) and
    the other ``SERVICE_POINT_CODE_*`` constants: a karrio address
    carries one street line, sent as ``streetName``; the spec makes the street
    optional, so an address without one still runs the lookup on postal code
    and city.
    """
    return service_points_request(
        dict(
            country_code=recipient.country_code,
            postal_code=recipient.postal_code,
            city=recipient.city,
            street_name=recipient.address_line1,
            number_of_points=provider_units.SERVICE_POINT_CODE_WINDOW_SIZE,
            type_id=provider_units.SERVICE_POINT_CODE_TYPE_IDS[recipient.country_code],
            context=provider_units.SERVICE_POINT_CODE_CONTEXT,
        ),
        settings,
    )


def match_service_point_code(
    points: typing.List[dict], code: str
) -> typing.Optional[dict]:
    """Match a stripped service point code against normalized lookup points.

    ``servicePointId`` values are unique within a country, so the first id
    match wins. A matched point counts only when every member the booking
    synthesis needs is present (id, name, and the complete delivery address):
    a point missing an address member is treated as not found rather than
    booked from partial data.
    """
    target = str(code).strip()
    for point in points:
        if str(point.get("id") or "").strip() != target:
            continue
        return point if _is_complete(point) else None
    return None


def nearest_complete_service_point(
    points: typing.List[dict],
) -> typing.Optional[dict]:
    """The point with the smallest reported distance that the booking can synthesize.

    A point missing its id, name or a delivery address member is skipped.
    Among the rest, equal distances keep the carrier's order, and a point
    whose ``distance`` (Service Points v5 ``routeDistance``) is missing or
    not a finite number sorts after every point that has one, so a window
    without distances yields its first complete point.
    """
    return min(
        (point for point in points if _is_complete(point)),
        key=_distance_rank,
        default=None,
    )


def is_empty_window(response: dict) -> bool:
    """Whether a lookup body is PostNord's answer to a search with no points.

    Test mode answers it with an HTTP 400 compositeFault whose only faults
    are API-400 "No service points found"
    (tests/postnord/fixtures/sandbox/p9-type-id-dk-4.response.json).
    """
    information = response.get("servicePointInformationResponse") or {}
    faults = (information.get("compositeFault") or {}).get("faults") or []
    return (
        not information.get("servicePoints")
        and bool(faults)
        and all(
            fault.get("faultCode") == "API-400"
            and str(fault.get("explanationText") or "").strip().lower()
            == "no service points found"
            for fault in faults
        )
    )


def _distance_rank(point: dict) -> typing.Tuple[bool, float]:
    distance = _distance(point.get("distance"))
    return (distance is None, distance if distance is not None else 0.0)


def _distance(value: typing.Any) -> typing.Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        distance = float(value)
    except ValueError:
        return None
    return distance if math.isfinite(distance) else None


def _is_complete(point: dict) -> bool:
    address = point.get("address") or {}
    return all(
        [
            str(point.get("id") or "").strip(),
            point.get("name"),
            address.get("address_line1"),
            address.get("city"),
            address.get("postal_code"),
            address.get("country_code"),
        ]
    )


def _normalize_service_point(point: dict) -> dict:
    """Normalize one ``ServicePointInformationStore`` to the connector dict shape."""
    visiting = point.get("visitingAddress") or {}
    delivery = point.get("deliveryAddress") or visiting
    coordinate = next(iter(point.get("coordinates") or []), {})
    point_type = point.get("type") or {}
    type_id = point_type.get("typeId")
    # Keep ``type`` a string: typeId is numeric in the spec, so coerce the
    # fallback rather than emit a mixed str/int field.
    type_label = point_type.get("typeName") or (
        str(type_id) if type_id is not None else None
    )

    def _address(address: dict) -> dict:
        return lib.to_dict(
            {
                "address_line1": lib.text(
                    address.get("streetName"), address.get("streetNumber")
                ),
                "city": address.get("city"),
                "postal_code": address.get("postalCode"),
                "country_code": address.get("countryCode"),
            }
        ) or None

    return lib.to_dict(
        {
            "id": point.get("servicePointId"),
            "name": point.get("name"),
            "type": type_label,
            # The deliveryAddress is the EDI/label address; the visiting
            # address guides the customer to the point (Service Points v5 docs).
            "address": _address(delivery),
            "visiting_address": _address(visiting) if visiting else None,
            "coordinates": lib.to_dict(
                {
                    "northing": coordinate.get("northing"),
                    "easting": coordinate.get("easting"),
                    "sr_id": coordinate.get("srId"),
                }
            )
            or None,
            "opening_hours": point.get("openingHours"),
            "distance": point.get("routeDistance"),
        }
    )
