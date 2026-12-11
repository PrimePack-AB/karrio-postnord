"""Karrio PostNord client proxy."""

import attr
import datetime
import http.client
import typing
import karrio.lib as lib
import karrio.api.proxy as proxy
import karrio.schemas.postnord.labels_ids_request as postnord_labels
import karrio.schemas.postnord.shipment_response as postnord_res
import karrio.mappers.postnord.settings as provider_settings
import karrio.providers.postnord.error as provider_error
import karrio.providers.postnord.service_points as provider_service_points
import karrio.providers.postnord.shipment.create as provider_shipment
import karrio.providers.postnord.units as provider_units
from karrio.universal.mappers.rating_proxy import RatingMixinProxy


class Proxy(proxy.Proxy):
    settings: provider_settings.Settings

    def get_rates(self, request: lib.Serializable) -> lib.Deserializable:
        """Resolve static prices, optionally enriching with transit times.

        PostNord has no live money-rate API, so PRICE resolution delegates to
        the universal rating mixin (server-side RateSheet). Transit-time
        enrichment is opt-in via the ``enable_transit_times`` connection config
        flag (default off), because PostNord returns 403 "Invalid API Key" on
        the Transit Time API for keys not subscribed to that product. When the
        flag is disabled the universal rate result is returned unchanged with no
        carrier call.

        When enabled, one ``GET /rest/transport/v2/transittime/addresstoaddress``
        call is issued per rate request to obtain accurate transit days,
        estimated delivery dates, and per-service bookability. The transit
        results are threaded to ``parse_rate_response`` via the returned
        ``Deserializable.ctx``.

        A transit outage never breaks price rating: the call is guarded, and on
        failure an empty result set plus a ``transit_degraded`` marker is placed
        on the context so the parser can surface a warning and skip filtering.
        """
        rate_response = RatingMixinProxy.get_rates(self, request)

        if not self.settings.connection_config.enable_transit_times.state:
            return rate_response

        payload = request.serialize()
        transit_ctx = self._get_transit_times(payload)

        return lib.Deserializable(
            rate_response.deserialize(),
            ctx=transit_ctx,
        )

    def _get_transit_times(self, payload) -> dict:
        """Call the Transit Time V2 API and parse it into a service-code map.

        Returns ``{"transit_results": {basicServiceCode: {transit_days,
        estimated_delivery, is_bookable, is_supported, no_transit_data}}}`` on
        success, or
        ``{"transit_results": {}, "transit_degraded": True,
        "transit_degrade_reason": ...}`` when the call fails, returns a non-200
        body, or cannot be parsed. ``transit_degrade_reason`` is ``"unauthorized"``
        when PostNord rejects the key for the Transit Time product (401/403), so
        the parser can explain the cause and point to the opt-in setting.
        """
        service_codes = ",".join(
            s.carrier_service_code
            for s in self.settings.shipping_services
            if s.active and s.carrier_service_code
        )

        response = lib.failsafe(
            lambda: lib.request(
                url=self._url(
                    "/rest/transport/v2/transittime/addresstoaddress",
                    startTime=datetime.datetime.now().isoformat(timespec="seconds"),
                    originPostalCode=payload.shipper.postal_code,
                    originCountryCode=payload.shipper.country_code,
                    destinationPostalCode=payload.recipient.postal_code,
                    destinationCountryCode=payload.recipient.country_code,
                    serviceCodes=service_codes or None,
                ),
                trace=self.trace_as("json"),
                method="GET",
            )
        )

        results = _parse_transit_times(response)
        if results is None:
            return {
                "transit_results": {},
                "transit_degraded": True,
                "transit_degrade_reason": _degrade_reason(response),
            }

        return {"transit_results": results}

    def _url(self, path: str, **params) -> str:
        """Build a PostNord URL with the apikey appended as a query parameter.

        Every PostNord endpoint is apikey-authenticated via the query string
        (the Booking/Pickup/Tracking specs are ``SECURED: False``), so the
        credential always travels in the URL rather than a header.
        """
        query = lib.to_query_string(
            {"apikey": self.settings.apikey, **{k: v for k, v in params.items() if v is not None}}
        )
        return f"{self.settings.server_url}{path}?{query}"

    def create_shipment(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # options.postnord_service_point_code resolves before anything is
        # sent: one budget-free nearest lookup turns the code into the six
        # explicit detail options and the pure request builder re-runs on the
        # enriched payload, so the deliveryParty and the A7 append flow
        # through the unchanged build code. A code outside the ten-nearest
        # window, or a failed lookup, never books: the resolver's fault body
        # flows through the regular error parser into a Message (the
        # entry_code build-fault precedent).
        resolution = request.ctx.get("service_point_resolution")
        if resolution is not None:
            resolved = self._resolve_service_point_code(resolution)
            if isinstance(resolved, lib.Deserializable):
                return resolved
            request = resolved

        # options.postnord_service_point_auto_select books the first complete
        # point of the same nearest lookup. Unlike the code resolution, a
        # lookup that fails as a request (a timeout, a connection error, a
        # 5xx) raises ServicePointLookupFailed, so the SDK reports it as an
        # internal error that names the lookup and callers can retry it; only
        # an answered lookup becomes a fault body.
        auto_selected_point = None
        auto_select = request.ctx.get("service_point_auto_select")
        if auto_select is not None:
            selected = self._auto_select_service_point(auto_select)
            if isinstance(selected, lib.Deserializable):
                return selected
            request, auto_selected_point = selected

        # Format is selected by endpoint path: /labels/zpl for ZPL, else
        # /labels/pdf (default). Both take the identical ediInstruction body and
        # return the identical ediLabelResponse. The physical size travels as the
        # labelType query param; an unset label_size is dropped by _url so
        # PostNord defaults to standard.
        label_type = (request.ctx.get("label_type") or "PDF").upper()
        label_path = (
            "/rest/shipment/v3/edi/labels/zpl"
            if label_type == "ZPL"
            else "/rest/shipment/v3/edi/labels/pdf"
        )

        # A build-time rejection (entry_code over length, a missing mandatory
        # notification) must not reach PostNord: request building runs outside
        # the SDK's fail_safe, so the provider flags the violation in ctx and
        # this synthesized fault flows through the regular error parser into a
        # Message instead of an unstructured exception.
        build_faults = [
            dict(faultCode=fault_code, explanationText=request.ctx[key])
            for key, fault_code in (
                ("entry_code_error", "ENTRY_CODE_LENGTH"),
                ("notification_error", "NOTIFICATION_REQUIRED"),
            )
            if request.ctx.get(key)
        ]
        if build_faults:
            return lib.Deserializable(
                dict(compositeFault=dict(faults=build_faults)),
                lib.to_dict,
                request.ctx,
            )

        response = lib.request(
            url=self._url(
                label_path,
                labelType=self.settings.connection_config.label_size.state,
                locale=request.ctx.get("locale"),
            ),
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        # Bookings with embedded customs data fetch the standalone customs
        # document PostNord composed by printId so the parser can attach it
        # next to the label (the booking's own printout is left unchanged):
        # always for customs-invoice parcel products, and for
        # declaration-structured services (CN22 letters, CN23 International
        # Parcel) only when the standalone customs documents opt-in is set.
        structure = provider_units.customs_structure(
            request.ctx.get("basic_service_code")
        )
        customs_ctx = lib.identity(
            self._get_customs_printouts(response, label_type)
            if request.ctx.get("customs_declared")
            and (
                structure == provider_units.CustomsStructure.customs_invoice
                or (
                    structure
                    in (
                        provider_units.CustomsStructure.cn22,
                        provider_units.CustomsStructure.cn23,
                    )
                    and request.ctx.get("standalone_customs_documents")
                )
            )
            else {}
        )

        return lib.Deserializable(
            response,
            lib.to_dict,
            dict(
                request.ctx,
                **customs_ctx,
                **(
                    dict(auto_selected_service_point=auto_selected_point)
                    if auto_selected_point
                    else {}
                ),
            ),
        )

    def _auto_select_service_point(
        self, auto_select: dict
    ) -> typing.Union[typing.Tuple[lib.Serializable, dict], lib.Deserializable]:
        """Choose the first complete nearest point for an auto-select booking.

        Returns the booking request rebuilt with the point's six explicit
        detail options and the ``meta.service_point`` record, or the fault
        response to return in place of a booking: the lookup's own error body,
        or a synthesized ``SERVICE_POINT_NOT_FOUND`` naming the searched
        address when the window holds no complete point. A lookup that fails
        as a request raises ``ServicePointLookupFailed``.
        """
        payload = auto_select["payload"]
        recipient = payload.recipient
        lookup = provider_service_points.service_point_resolution_request(
            recipient, self.settings
        )
        try:
            response = lib.request(
                url=self._url(lookup.ctx["path"], **lookup.serialize()),
                trace=self.trace_as("json"),
                method="GET",
                on_error=_raise_server_error,
            )
        except (OSError, http.client.HTTPException, _LookupServerError) as failure:
            raise ServicePointLookupFailed(failure) from failure

        body = lib.failsafe(lambda: lib.to_dict(response))
        if not isinstance(body, dict):
            return _fault_response(
                dict(
                    message="service point lookup returned an unreadable body: "
                    f"{response}"
                )
            )

        information = body.get("servicePointInformationResponse") or {}
        points, lookup_messages = provider_service_points.parse_service_points_response(
            lib.Deserializable(body, lib.identity), self.settings
        )
        if lookup_messages and not provider_service_points.is_empty_window(body):
            return _fault_response(
                information
                if provider_error.parse_error_response(information, self.settings)
                else body
            )

        point = provider_service_points.first_complete_service_point(points)
        if point is None:
            searched = dict(
                street=recipient.address_line1,
                postal_code=recipient.postal_code,
                city=recipient.city,
                country_code=recipient.country_code,
            )
            return _fault_response(
                dict(
                    compositeFault=dict(
                        faults=[
                            dict(
                                faultCode=provider_units.SERVICE_POINT_NOT_FOUND,
                                explanationText=(
                                    "options.postnord_service_point_auto_select "
                                    "found no service point near "
                                    + ", ".join(
                                        part
                                        for part in (
                                            searched["street"],
                                            lib.text(
                                                searched["postal_code"],
                                                searched["city"],
                                            ),
                                            searched["country_code"],
                                        )
                                        if part
                                    )
                                ),
                                faultReferences=[
                                    dict(key=key, value=value)
                                    for key, value in searched.items()
                                    if value
                                ],
                            )
                        ]
                    )
                )
            )

        options = {
            key: value
            for key, value in (payload.options or {}).items()
            if key
            != provider_units.ShippingOption.postnord_service_point_auto_select.name
        }
        details = _service_point_code_options(point)
        enriched = attr.evolve(payload, options={**options, **details})
        option = provider_units.ShippingOption
        return provider_shipment.shipment_request(enriched, self.settings), dict(
            id=details[option.postnord_service_point_id.name],
            name=details[option.postnord_service_point_name.name],
            street=details[option.postnord_service_point_street.name],
            postal_code=details[option.postnord_service_point_postal_code.name],
            city=details[option.postnord_service_point_city.name],
            country_code=details[option.postnord_service_point_country_code.name],
            auto_selected=True,
        )

    def _resolve_service_point_code(
        self, resolution: dict
    ) -> typing.Union[lib.Serializable, lib.Deserializable]:
        """Resolve ``options.postnord_service_point_code`` to a bookable request.

        Runs the nearest lookup anchored on the recipient address, matches the
        stripped code against the returned points, and re-runs the pure
        request builder on the payload enriched with the matched point's six
        explicit detail options. Returns the rebuilt booking request on a
        hit, or the fault response to return in place of a booking
        otherwise: the fault body is the lookup's own error body (wrapper
        composite faults, the API-gateway auth envelope) or a synthesized
        ``SERVICE_POINT_CODE_NOT_FOUND`` composite fault naming the window's
        candidate ids, and flows through the regular booking error parser —
        a transport failure synthesizes a plain ``message`` body the parser
        also surfaces.
        """
        payload = resolution["payload"]
        lookup = provider_service_points.service_point_resolution_request(
            payload.recipient, self.settings
        )
        try:
            response = lib.request(
                url=self._url(lookup.ctx["path"], **lookup.serialize()),
                trace=self.trace_as("json"),
                method="GET",
            )
        except (OSError, http.client.HTTPException) as failure:
            return _fault_response(dict(message=f"service point lookup failed: {failure}"))

        body = lib.failsafe(lambda: lib.to_dict(response))
        if not isinstance(body, dict):
            return _fault_response(
                dict(
                    message="service point lookup returned an unreadable body: "
                    f"{response}"
                )
            )

        information = body.get("servicePointInformationResponse") or {}
        points, lookup_messages = provider_service_points.parse_service_points_response(
            lib.Deserializable(body, lib.identity), self.settings
        )
        if lookup_messages:
            return _fault_response(
                information
                if provider_error.parse_error_response(information, self.settings)
                else body
            )

        point = provider_service_points.match_service_point_code(
            points, resolution["code"]
        )
        if point is None:
            candidate_ids = ", ".join(
                str(candidate.get("id")) for candidate in points if candidate.get("id")
            )
            return _fault_response(
                dict(
                    compositeFault=dict(
                        faults=[
                            dict(
                                faultCode=provider_units.SERVICE_POINT_CODE_NOT_FOUND,
                                explanationText=(
                                    f"options.postnord_service_point_code "
                                    f"{resolution['code']!r} matched none of the "
                                    f"{len(points)} nearest service points"
                                    + (
                                        f"; candidate ids: {candidate_ids}"
                                        if candidate_ids
                                        else "; the lookup returned no service points"
                                    )
                                ),
                            )
                        ]
                    )
                )
            )

        options = {
            key: value
            for key, value in (payload.options or {}).items()
            if key != provider_units.ShippingOption.postnord_service_point_code.name
        }
        enriched = attr.evolve(
            payload, options={**options, **_service_point_code_options(point)}
        )
        return provider_shipment.shipment_request(enriched, self.settings)

    def _get_customs_printouts(self, response: str, label_type: str) -> dict:
        """Fetch the standalone customs printouts for a customs booking.

        Issues ``POST /rest/shipment/v3/labels/ids/{pdf,zpl}`` (matching the
        booking's label format) keyed by the printId accompanying the booking
        response's first assigned item id
        (``shipment.create._first_print_id`` — ``/v3/labels/ids`` resolves
        printIds, not item ids; the item id is the fallback when PostNord
        allocated no printId) with ``definePrintout=onlyCustomsDeclarations``.
        Returns ctx additions for the parser: ``customs_printouts`` (the
        response's ``labelPrintout`` entries) on success, or
        ``customs_printout_error`` (the error body, or a synthesized one on
        transport failure) on failure — the booking itself is unaffected
        either way (fail-open). A body that parses as a ``labelPrintout``
        array is also checked for per-id failures (``itemIds`` members with
        ``status`` ``FAIL``), so a ``customs_printout_error`` can accompany
        ``customs_printouts`` when only some ids produced printouts; and an
        OK body carrying no printout data at all (observed live as an
        all-zero ``printoutComposition`` before a declaration exists)
        surfaces a synthesized no-customs-documents message instead of
        silence.
        """
        booking = lib.failsafe(
            lambda: lib.to_object(
                postnord_res.ShipmentResponseType, lib.to_dict(response)
            ).bookingResponse
        )
        item_id = provider_shipment._first_item_id(booking)
        if not item_id:
            return {}

        target_id = provider_shipment._first_print_id(booking) or item_id
        ids = [postnord_labels.LabelsIDSRequestElementType(id=target_id)]

        try:
            customs_response = lib.request(
                url=self._url(
                    f"/rest/shipment/v3/labels/ids/{label_type.lower()}",
                    definePrintout="onlyCustomsDeclarations",
                ),
                data=lib.to_json(lib.to_dict(ids)),
                trace=self.trace_as("json"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
        except (OSError, http.client.HTTPException) as error:
            # lib.request returns HTTP error bodies as strings; what it raises
            # instead are transport failures — socket-level errors (URLError,
            # ConnectionError, TimeoutError) are OSError subclasses, while
            # http.client protocol faults (BadStatusLine, IncompleteRead) are
            # HTTPException subclasses.
            return dict(
                customs_printout_error=dict(
                    message=f"customs document retrieval failed: {error}"
                )
            )

        printouts = lib.failsafe(lambda: lib.to_dict(customs_response))
        if isinstance(printouts, list):
            failure = _per_id_failure(printouts)
            if failure is not None:
                return dict(customs_printouts=printouts, customs_printout_error=failure)
            if not _has_printout_data(printouts):
                return dict(
                    customs_printouts=printouts,
                    customs_printout_error=dict(
                        message=(
                            "no customs documents in by-id response for "
                            f"item id: {item_id}"
                        )
                    ),
                )
            return dict(customs_printouts=printouts)
        if isinstance(printouts, dict):
            return dict(customs_printout_error=printouts)

        return dict(
            customs_printout_error=dict(
                message=(
                    "customs document retrieval returned an unreadable body: "
                    f"{customs_response}"
                )
            )
        )

    def cancel_shipment(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # Placeholder endpoint: the id-based deleteEdiRequest delete route is
        # absent from the available swagger, so the {ids:[{id}]} body is POSTed to
        # /v3/edi, which safely rejects it. Pending the real delete endpoint URL
        # from PostNord's v3 reference manual (see shipment/cancel.py).
        response = lib.request(
            url=self._url("/rest/shipment/v3/edi"),
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        return lib.Deserializable(response, lib.to_dict)

    def create_manifest(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # PostNord has no manifest/scan-form endpoint; the operation is
        # unsupported and resolves to an explicit Message without an HTTP call.
        # Use schedule_pickup (/v3/pickups) to collect already-booked parcels.
        return lib.Deserializable("{}", lib.to_dict)

    def schedule_pickup(self, request: lib.Serializable) -> lib.Deserializable[str]:
        path = lib.identity(
            "/rest/shipment/v3/pickups/ids"
            if request.ctx.get("by_item_id")
            else "/rest/shipment/v3/pickups"
        )
        response = lib.request(
            url=self._url(path),
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        return lib.Deserializable(response, lib.to_dict)

    def modify_pickup(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # PostNord pickup bookings support only "Original" (no PUT/PATCH route);
        # modifying is unsupported and resolves to an explicit Message.
        return lib.Deserializable("{}", lib.to_dict)

    def cancel_pickup(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # PostNord exposes no pickup cancel/DELETE route; cancelling is
        # unsupported and resolves to an explicit Message.
        return lib.Deserializable("{}", lib.to_dict)

    def find_service_points(self, request: lib.Serializable) -> lib.Deserializable[dict]:
        # Service Points v5 lookup (GET, apikey). The provider request carries the
        # chosen endpoint path (byaddress/bycoordinates) on its ctx; the v5 base
        # path is /rest/businesslocation per the spec's `servers` entry.
        response = lib.request(
            url=self._url(request.ctx["path"], **request.serialize()),
            trace=self.trace_as("json"),
            method="GET",
        )

        return lib.Deserializable(response, lib.to_dict)

    def create_customs_declaration(self, request: lib.Serializable) -> lib.Deserializable[dict]:
        # Customs declaration for an already-booked item id (POST /v3/customs/
        # declaration, apikey). The body is the [declaration] array the provider
        # request builder produced; an explicit consumer call, so rejections
        # (e.g. "EDI must have been sent earlier") flow through the regular
        # error parser instead of the fail-open pattern used for the implicit
        # booking fetch.
        response = lib.request(
            url=self._url("/rest/shipment/v3/customs/declaration"),
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        return lib.Deserializable(response, lib.to_dict)

    def create_customs_declaration_pdf(self, request: lib.Serializable) -> lib.Deserializable[dict]:
        # PDF variant of the customs declaration (POST /v3/customs/declaration/
        # pdf): same declaration array, with the caller's rendering params
        # (paperSize/rotate/multiPDF/alignment) carried on the request ctx as
        # query parameters by the provider request builder. The response adds
        # the rendered labelPrintout documents.
        response = lib.request(
            url=self._url("/rest/shipment/v3/customs/declaration/pdf", **request.ctx),
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        return lib.Deserializable(response, lib.to_dict)

    def get_tracking(self, request: lib.Serializable) -> lib.Deserializable[str]:
        # Track & Trace v7 (findByIdentifier): GET
        # /rest/shipment/v7/trackandtrace/id/{id}/public?apikey=…&locale=…
        # where {id} is the karrio tracking_number (the allocated itemId). The
        # tracking provider serializes a list of {id, locale} dicts. When the
        # apikey is not authorized for the T&T product PostNord returns the
        # gateway 403 envelope; the parser degrades that to the link-only result.
        response = lib.run_asynchronously(
            lambda query: (
                query["id"],
                lib.request(
                    url=self._url(
                        f"/rest/shipment/v7/trackandtrace/id/{query['id']}/public",
                        locale=query.get("locale"),
                    ),
                    trace=self.trace_as("json"),
                    method="GET",
                ),
            ),
            request.serialize(),
        )

        return lib.Deserializable(
            response,
            lambda res: [(identifier, lib.to_dict(data)) for identifier, data in res],
        )


def _fault_response(body: dict) -> lib.Deserializable:
    """A fault body as the response to return in place of a booking."""
    return lib.Deserializable(body, lib.identity)


def _raise_server_error(error) -> str:
    """``lib.request`` error handler: a 5xx raises, any other status returns its body.

    The raised text follows ``lib.error_decoder``'s ``HTTP {code}: {detail}``
    form; a 4xx body (a lookup fault, the API-gateway envelope) goes on to
    the error parser.
    """
    body = lib.decode(error.read())
    if error.code >= 500:
        detail = body.strip()[:500] if body.strip() else error.reason
        raise _LookupServerError(f"HTTP {error.code}: {detail}")
    return body


class _LookupServerError(Exception):
    """A lookup answered with a 5xx, in ``lib.error_decoder``'s text form."""


class ServicePointLookupFailed(Exception):
    """An auto-select lookup that failed as a request; no booking was sent.

    The SDK reports it as ``SHIPPING_SDK_INTERNAL_ERROR`` with this text,
    whose ``service point lookup failed: `` prefix callers match on.
    """

    def __init__(self, failure: BaseException):
        super().__init__(f"service point lookup failed: {failure}")


def _service_point_code_options(point: dict) -> dict:
    """The six explicit service point options synthesized from a matched point.

    The values come from the point's normalized delivery address (the
    EDI/label address, not the visiting address), with the street as the
    joined street name and number the normalization already produced.
    """
    option = provider_units.ShippingOption
    address = point["address"]
    return {
        option.postnord_service_point_id.name: str(point["id"]),
        option.postnord_service_point_name.name: point["name"],
        option.postnord_service_point_street.name: address["address_line1"],
        option.postnord_service_point_city.name: address["city"],
        option.postnord_service_point_postal_code.name: address["postal_code"],
        option.postnord_service_point_country_code.name: address["country_code"],
    }


def _parse_transit_times(response):
    """Parse a Transit Time V2 response body into a service-code map.

    The V2 ``addresstoaddress`` operation returns a JSON array of
    ``TransitTimeV2`` objects. Each carries ``service.basicServiceCode``,
    ``estimatedTimeOfArrival`` (with ``dateOfDeparture``/``timeOfArrival`` or a
    ``dayRangeOfArrival.daysMaximum`` fallback), and an ``isBookable`` flag.

    Returns ``{basicServiceCode: {transit_days, estimated_delivery,
    is_bookable, is_supported, error_message, no_transit_data}}`` on an array
    body (an empty array yields an empty map, a successful "no transit info"
    result, not a degrade), or ``None`` to signal degrade when the body is
    missing, not a list (e.g. an error object), or unparseable.

    ``no_transit_data`` marks a service the transit system does not know at
    all (``isSupported=false``, e.g. "Requested service 'SE-37' not found.") —
    distinct from a route-level rejection (``isSupported=true``,
    ``isBookable=false``), where a real service is merely not serviceable for
    the requested route. The message-pattern check is a defensive fallback
    because the spec documents no not-found example payload.

    The response returns one entry per service *variant*: the bare service plus
    one per additional-service combination (e.g. ``18``, ``18+D6``, ``18+Q1``),
    and the variants frequently differ in bookability for a given route. The
    connector's catalog is keyed on the bare ``basicServiceCode`` only, so only
    the base entry (no ``additionalServices``) is mapped — otherwise a
    not-bookable variant would clobber a bookable base service and wrongly drop
    it from the rates.
    """
    if not response:
        return None

    entries = lib.failsafe(lambda: lib.to_dict(response))
    if not isinstance(entries, list):
        return None

    results: dict = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        service = entry.get("service") or {}
        if service.get("additionalServices"):
            continue  # variant entry; the catalog only has bare service codes
        code = service.get("basicServiceCode")
        if not code:
            continue

        eta = entry.get("estimatedTimeOfArrival") or {}
        error_message = entry.get("errorMessage")
        is_supported = entry.get("isSupported")
        results[code] = dict(
            transit_days=_compute_transit_days(eta),
            estimated_delivery=_estimated_delivery(eta),
            is_bookable=entry.get("isBookable"),
            is_supported=is_supported,
            error_message=error_message,
            no_transit_data=(
                is_supported is False
                or (error_message or "").startswith("Requested service")
            ),
        )

    return results


def _per_id_failure(printouts):
    """Return the first per-id failure body in a by-id labelPrintout array.

    The by-id printout endpoint can answer an HTTP error status with a body
    that still parses as a ``labelPrintout`` array: the failure is reported
    per id inside the ``itemIds`` members — either ``status`` ``FAIL`` or,
    as a superset, any ``errorResponse`` object present regardless of the
    member's status (observed live as ``{"message": "id not found"}``) —
    with no printout data at all. Without this check the failure would
    vanish — no document to attach, no error body reaching the parser. Both
    the verbatim ``errorResponse`` body and the fallback synthesis attribute
    the failed item id.
    """
    for entry in printouts:
        if not isinstance(entry, dict):
            continue
        for member in entry.get("itemIds") or []:
            if not isinstance(member, dict):
                continue
            failed = member.get("status") == "FAIL" or isinstance(
                member.get("errorResponse"), dict
            )
            if not failed:
                continue
            attribution = (
                "customs document retrieval failed for item id "
                f"{member.get('itemIds')}"
            )
            error = member.get("errorResponse")
            if isinstance(error, dict) and error.get("message"):
                return {**error, "message": f"{attribution}: {error['message']}"}
            return dict(message=attribution)
    return None


def _has_printout_data(printouts) -> bool:
    """Return whether any by-id labelPrintout entry carries printout data.

    ``_customs_documents`` attaches a document only for entries whose
    ``printout.data`` is set, so an OK body without any (observed live as an
    all-zero ``printoutComposition`` before a declaration exists) attaches
    nothing — the caller reports it instead of staying silent.
    """
    return any(
        isinstance(entry, dict) and bool((entry.get("printout") or {}).get("data"))
        for entry in printouts
    )


def _degrade_reason(response):
    """Classify why the transit lookup degraded.

    Returns ``"unauthorized"`` when PostNord's API-gateway rejected the key for
    the Transit Time product (the nested ``{"error": {"status_code": 401|403}}``
    envelope), else ``None`` for network/unparseable/other failures.
    """
    body = lib.failsafe(lambda: lib.to_dict(response))
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict) and error.get("status_code") in (401, 403):
        return "unauthorized"
    return None


def _estimated_delivery(eta: dict):
    """Return the estimated delivery date (YYYY-MM-DD) from an ETA object."""
    arrival = eta.get("timeOfArrival")
    if not arrival:
        return None

    return lib.failsafe(
        lambda: lib.fdate(arrival, try_formats=["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"])
    )


def _compute_transit_days(eta: dict):
    """Derive transit days from an ETA, departure->arrival or day-range fallback."""
    departure = eta.get("dateOfDeparture") or eta.get("timeOfDeparture")
    arrival = eta.get("timeOfArrival")

    if departure and arrival:
        days = lib.failsafe(
            lambda: (
                lib.to_date(
                    arrival, try_formats=["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]
                ).date()
                - lib.to_date(
                    departure, try_formats=["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]
                ).date()
            ).days
        )
        if days is not None:
            return days

    day_range = eta.get("dayRangeOfArrival") or {}
    return day_range.get("daysMaximum")
