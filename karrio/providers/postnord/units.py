import re
import typing
import types
import karrio.lib as lib
import karrio.core.units as units
import karrio.core.models as models


class LabelType(lib.StrEnum):
    """PostNord label file formats.

    PostNord selects the file format by *endpoint path* (``/labels/pdf`` vs
    ``/labels/zpl``), not by a body/query field, so this enum resolves the
    unified ``payload.label_type`` to the value threaded through
    ``Serializable.ctx`` to the proxy.
    """

    PDF = "PDF"
    ZPL = "ZPL"

    """ Unified label type mapping """
    PDF_4x6 = PDF
    ZPL_4x6 = ZPL


class LabelSize(lib.StrEnum):
    """PostNord physical label-size tokens (the ``labelType`` query parameter).

    ``standard`` (190×105mm) and ``small`` (75×105mm) apply to both endpoints;
    ``ste`` (190×105mm, special alignment) is PDF-only and ignored/defaulted on
    the ZPL endpoint. An unset size sends no ``labelType`` and PostNord defaults
    to ``standard``.
    """

    standard = "standard"
    small = "small"
    ste = "ste"


class NotificationChannel(lib.StrEnum):
    """``postnord_default_notification`` entries, mapped to the code each books."""

    sms = "A3"
    email = "A4"
    letter = "A2"


class PhoneNumberPolicy(lib.StrEnum):
    """``postnord_phone_number_policy`` values for the booking's party phones.

    ``always`` sends each party's phone number. ``omit_when_email_suffices``
    drops a party's ``phoneNo`` and ``smsNo`` when the party has an email and
    neither the basic service (PRODUCT_PHONE_PARTIES) nor, for the consignee,
    a booked additional service (CONSIGNEE_PHONE_SERVICES) needs its phone.
    ``omit_unless_required`` drops them under the same need rule whether or
    not the party has an email.
    """

    always = "always"
    omit_when_email_suffices = "omit_when_email_suffices"
    omit_unless_required = "omit_unless_required"


# postnord_default_notification presets released in 2026.10.4, accepted as the
# channel orders they named.
LEGACY_NOTIFICATION_PRESETS: typing.Dict[str, typing.Tuple[str, ...]] = {
    "sms_then_email": ("sms", "email"),
    "email_then_sms": ("email", "sms"),
}


class ConnectionConfig(lib.Enum):
    """PostNord connection configuration options."""

    # Per-connection default label file format (PDF/ZPL); overridden per request
    # by payload.label_type. Selected by endpoint path in the proxy.
    label_type = lib.OptionEnum("label_type", LabelType, "PDF")
    # PostNord physical label size, sent as the labelType query parameter.
    # Unset -> no labelType param -> PostNord defaults to standard.
    label_size = lib.OptionEnum("label_size", LabelSize)
    # Booking/notification language (lowercase ISO 639-1); sent as the query
    # `locale` and uppercased as the body `language` element.
    language = lib.OptionEnum("language", str, "en")

    shipping_options = lib.OptionEnum("shipping_options", list)
    shipping_services = lib.OptionEnum("shipping_services", list)

    # When enabled, rate() calls PostNord's Transit Time API to enrich rates
    # with accurate transit days, estimated delivery, and per-service
    # bookability. Requires the apikey be subscribed to PostNord's Transit Time
    # product; otherwise the call returns 403 "Invalid API Key". Default off.
    enable_transit_times = lib.OptionEnum("enable_transit_times", bool, False)

    # Opt-in toggles for gated letter services (see SERVICE_AVAILABILITY). Off by
    # default so the rate catalog is unchanged until a merchant enables them.
    offer_tracked_letter = lib.OptionEnum("offer_tracked_letter", bool, False)
    offer_export_letter = lib.OptionEnum("offer_export_letter", bool, False)

    # When enabled, a shipment with no explicit options.language and no
    # config.language resolves its locale from the recipient's country code
    # (see CountryLocale); other countries fall back to "en". Default off.
    locale_by_recipient = lib.OptionEnum("locale_by_recipient", bool, False)

    # Connection default for attaching the standalone customs document of
    # CN22-structured bookings; overridden per shipment by the options key of
    # the same name. Not a ShippingOption, whose truthy members are sent to
    # PostNord as additionalServiceCode.
    postnord_standalone_customs_documents = lib.OptionEnum(
        "postnord_standalone_customs_documents", bool, False
    )

    # Consignee notification booked when a service that requires one (see
    # NOTIFICATION_REQUIRED_SERVICES) is requested with none: an ordered list of
    # NotificationChannel names. Unset rejects such a request.
    postnord_default_notification = lib.OptionEnum(
        "postnord_default_notification", typing.List[NotificationChannel]
    )

    # Connection default for which party phone numbers the shipment booking
    # sends; overridden per shipment by the options key of the same name.
    # Unset or unknown resolves to PhoneNumberPolicy.always.
    postnord_phone_number_policy = lib.OptionEnum(
        "postnord_phone_number_policy", PhoneNumberPolicy
    )


class CountryLocale:
    """Map recipient country codes to PostNord's Nordic locales.

    Keys are ISO 3166-1 alpha-2 country codes, not language codes
    (Denmark is DK; DA is the Danish language). Countries outside the
    mapping fall back to "en" via `lookup`.
    """

    MAPPING = dict(SE="sv", DK="da", NO="no", FI="fi")

    @classmethod
    def lookup(cls, country_code: typing.Optional[str]) -> typing.Optional[str]:
        return cls.MAPPING.get((country_code or "").upper())


class PackagingType(lib.StrEnum):
    """PostNord packageTypeCode values."""

    postnord_parcel = "PC"
    postnord_eur_pallet = "PE"
    postnord_half_pallet = "AF"
    postnord_quarter_pallet = "OA"
    postnord_special_pallet = "OF"
    postnord_cage_roll = "CW"
    postnord_box = "BX"
    postnord_envelope = "EN"

    """ Unified Packaging type mapping """
    envelope = postnord_envelope
    pak = postnord_parcel
    tube = postnord_parcel
    pallet = postnord_eur_pallet
    small_box = postnord_box
    medium_box = postnord_box
    large_box = postnord_box
    your_packaging = postnord_parcel


class ShippingService(lib.StrEnum):
    """PostNord basicServiceCode values.

    Reconciled against the authoritative merchant service catalog
    (issuerCode/service pairs). basicServiceCode is a free-form string in
    PostNord's Booking API (no closed enum), so these are the products the
    merchant's PostNord agreement exposes.
    """

    # Parcel — domestic & Nordic
    postnord_mypack_home = "17"
    postnord_mypack_home_no = "32"          # Norway variant of MyPack Home
    postnord_parcel = "18"
    postnord_parcel_special = "57"
    postnord_mypack_collect = "19"
    postnord_home_small = "11"              # delivery-options labels 11 "mailbox (SE)"
    postnord_mypack_home_small = "30"
    postnord_retail_delivery = "59"
    postnord_foretagspaket_comeback = "51"

    # Returns
    postnord_return_pickup = "20"
    postnord_return = "24"

    # Express / InNight
    postnord_innight = "48"
    postnord_innight_reverse = "49"

    # Pallet & freight
    postnord_pallet = "52"
    postnord_pallett_special = "53"
    postnord_tompallsdistribution = "37"    # delivery-options also uses "37" as an additionalServiceCode
    postnord_groupage = "83"
    postnord_road_freight_europe = "84"     # Denmark markets this code as "Groupage Small"
    postnord_part_loads = "85"

    # International parcel
    postnord_postpaket_utrikes = "91"       # "International Parcel"; Denmark markets as "EMS"

    # Letters & registered mail (all but VV and AF are in DEFAULT_SERVICES)
    postnord_tracked = "04"                 # Denmark "PostNord Tracked" / "Tracked Letters"
    postnord_tracked_letter = "34"
    postnord_export_letter = "UX"           # "Export Letter Sweden"
    postnord_varubrev_first_class = "86"    # delivery-options labels 86 "express-mailbox (SE)"
    postnord_expressbrev = "LX"
    postnord_rek = "RR"                     # registered mail
    postnord_rek_retur = "RK"
    postnord_rek_extra = "RL"
    postnord_rekommanderet_brev = "RE"      # Denmark
    postnord_rekommanderet_quickbrev = "RQ" # Denmark
    postnord_varde = "VV"                   # insured value
    postnord_afleveringsattest = "AF"       # Denmark; PackagingType.postnord_half_pallet also uses "AF" (different API field)


class ShippingOption(lib.Enum):
    """PostNord additionalServiceCode values."""

    postnord_cod = lib.OptionEnum("A1", float, meta=dict(category="COD"))
    postnord_insurance = lib.OptionEnum("A5", float, meta=dict(category="INSURANCE"))
    postnord_optional_service_point = lib.OptionEnum("A7", bool)
    postnord_flexchange = lib.OptionEnum("C7", bool)
    postnord_collect_in_store = lib.OptionEnum("E4", bool)
    postnord_early_collect = lib.OptionEnum("F6", bool)

    # Code 65 is documented in the delivery-options DeliveryType narrative as the
    # additional service code carried by pallet (52) and groupage (83) options.
    postnord_pallet_groupage = lib.OptionEnum("65", bool, meta=dict(category="HANDLING"))

    # Consignee notification channels (PostNord General Descriptions; codes
    # current per Read This First v22.7). Each code uses the matching contact
    # slot on the consignee party; notification language follows the booking
    # `locale` query parameter. Notifications are opt-in: booking no code
    # means no notification, and channels combine freely (additive model).
    postnord_notify_by_letter = lib.OptionEnum("A2", bool)
    postnord_notify_by_sms = lib.OptionEnum("A3", bool)
    postnord_notify_by_email = lib.OptionEnum("A4", bool)
    postnord_notify_by_phone = lib.OptionEnum("A9", bool)
    postnord_driver_notification = lib.OptionEnum("B8", bool)

    # Chosen service point booking (Service Points v5 lookup + Shipping v3
    # EDI deliveryParty): shipment/create.py pairs the id with partyIdType
    # "156" and appends A7; the detail members mirror the dhl_freight_sweden
    # servicepoint pattern. Their codes are not additionalServiceCode values,
    # so SERVICE_POINT_DETAIL_OPTIONS keeps them out of the code list.
    postnord_service_point_id = lib.OptionEnum("servicepoint", str)
    postnord_service_point_name = lib.OptionEnum("servicepointName", str)
    postnord_service_point_street = lib.OptionEnum("servicepointStreet", str)
    postnord_service_point_city = lib.OptionEnum("servicepointCity", str)
    postnord_service_point_postal_code = lib.OptionEnum(
        "servicepointPostalCode", str
    )
    postnord_service_point_country_code = lib.OptionEnum(
        "servicepointCountryCode", str
    )

    # Booking-time code resolution: the caller passes a servicePointId alone
    # and the proxy resolves it through the nearest lookup into the six
    # detail options above. Consumed by the connector before the booking is
    # sent; the wire code is inert, so SERVICE_POINT_CODE_OPTIONS keeps it
    # out of the code list.
    postnord_service_point_code = lib.OptionEnum("servicepointCode", str)

    # Booking-time auto-select: on MyPack Collect (19) with neither a code
    # nor an explicit point, the proxy books the nearest complete point of the
    # same nearest lookup and reports it as meta.service_point. Inert on the
    # wire, so SERVICE_POINT_AUTO_SELECT_OPTIONS keeps it out of the code list.
    postnord_service_point_auto_select = lib.OptionEnum(
        "servicepointAutoSelect", bool, meta=dict(category="PUDO")
    )

    """ Unified Option type mapping """
    cash_on_delivery = postnord_cod
    insurance = postnord_insurance
    sms_notification = postnord_notify_by_sms
    email_notification = postnord_notify_by_email


# PostNord General Descriptions, MyPack Collect (19): one of Notification by
# Letter (A2), SMS (A3) or E-mail (A4) must be booked; A2 is not available to
# countries outside the Nordics.
NOTIFICATION_REQUIRED_SERVICES: typing.Dict[str, typing.Tuple[str, ...]] = {
    "19": ("A2", "A3", "A4"),
}
NORDIC_COUNTRIES = frozenset({"SE", "DK", "NO", "FI"})

NOTIFICATION_CONTACTS: typing.Dict[str, str] = {"A3": "phone_number", "A4": "email"}
NOTIFICATION_DEFAULTED = "postnord_notification_defaulted"

# Additional services that reach the consignee by phone: SMS (A3), phone
# notification (A9) and driver notification (B8). Booking one keeps the
# consignee phone under the omitting PhoneNumberPolicy values.
CONSIGNEE_PHONE_SERVICES = frozenset(
    {
        ShippingOption.postnord_notify_by_sms.value.code,
        ShippingOption.postnord_notify_by_phone.value.code,
        ShippingOption.postnord_driver_notification.value.code,
    }
)


class PartyRole(lib.StrEnum):
    """Booking parties whose contact data a product rule can require."""

    consignor = "consignor"
    consignee = "consignee"


# PostNord General Descriptions: the parties whose phone the basic service
# requires, kept under the omitting PhoneNumberPolicy values. Parcel (18)
# makes the consignee phone mandatory, Return Pickup (20) SMS on both parties,
# and Return (24) e-mail and SMS on the return part; "return part" does not
# name a party, so 24 keeps both phones as the safe reading.
PRODUCT_PHONE_PARTIES: typing.Dict[str, typing.FrozenSet[PartyRole]] = {
    ShippingService.postnord_parcel.value: frozenset({PartyRole.consignee}),
    ShippingService.postnord_return_pickup.value: frozenset(
        {PartyRole.consignor, PartyRole.consignee}
    ),
    ShippingService.postnord_return.value: frozenset(
        {PartyRole.consignor, PartyRole.consignee}
    ),
}


def phone_number_policy(requested: typing.Any, configured: typing.Any) -> PhoneNumberPolicy:
    """Resolve ``postnord_phone_number_policy``: request option, else connection.

    A blank request value falls back to the connection config; an unset or
    unknown result resolves to ``always``, which sends every phone number.
    """
    unset = requested is None or (isinstance(requested, str) and not requested.strip())
    value = configured if unset else requested
    name = value.strip() if isinstance(value, str) else None
    return (
        PhoneNumberPolicy[name]
        if name in PhoneNumberPolicy.__members__
        else PhoneNumberPolicy.always
    )


def required_notification_codes(
    service: typing.Optional[str], recipient_country_code: typing.Optional[str]
) -> typing.Tuple[str, ...]:
    """Return the notification codes one of which the service must book, or ()."""
    return tuple(
        code
        for code in NOTIFICATION_REQUIRED_SERVICES.get(service or "", ())
        if code != "A2" or recipient_country_code in NORDIC_COUNTRIES
    )


def option_names(code: str) -> typing.List[str]:
    """Return the ShippingOption names, aliases included, that book ``code``."""
    return [
        name
        for name, member in ShippingOption.__members__.items()
        if getattr(member.value, "code", None) == code
    ]


def option_name(code: str) -> str:
    """Return the unified option name booking ``code``, else its PostNord name."""
    names = option_names(code)
    return next((name for name in names if not name.startswith("postnord_")), names[0])


# Option names whose truthy members are party data for the chosen service
# point, not additionalServiceCode values (see shipment/create.py).
SERVICE_POINT_DETAIL_OPTIONS = frozenset(
    {
        ShippingOption.postnord_service_point_id.name,
        ShippingOption.postnord_service_point_name.name,
        ShippingOption.postnord_service_point_street.name,
        ShippingOption.postnord_service_point_city.name,
        ShippingOption.postnord_service_point_postal_code.name,
        ShippingOption.postnord_service_point_country_code.name,
    }
)

# The code-resolution option joins the detail options in the
# additional_service_codes exclusion set: the proxy consumes it before the
# booking is sent, so its wire code never reaches PostNord.
SERVICE_POINT_CODE_OPTIONS = frozenset(
    {ShippingOption.postnord_service_point_code.name}
)

SERVICE_POINT_AUTO_SELECT_OPTIONS = frozenset(
    {ShippingOption.postnord_service_point_auto_select.name}
)


class CustomsOption(lib.Enum):
    """Unified ``customs.options`` registration identifiers.

    PostNord rejects a CN22 declaration carrying none of EORI/VOEC/IOSS
    (SACUS-BR-24062502), so these per-request values must reach the booking.
    ``voec_number`` and ``ioss_number`` are not members of the core
    ``karrio.core.units.CustomsOption`` enum, and the options helper drops
    keys unknown to both enums, so the booking converts customs options with
    this enum as the ``option_type`` (the seko pattern) to keep them visible.
    """

    eori_number = lib.OptionEnum("eori_number")
    voec_number = lib.OptionEnum("voec_number")
    ioss_number = lib.OptionEnum("ioss_number")


class CN22CategoryType:
    """Resolve unified ``customs.content_type`` to a CN22 ``categoryType``.

    PostNord documents six ``categoryOfItem.categoryType`` values
    (Booking APIs 3.5.29.1): GIFT, DOCUMENT, RETURNED GOODS, COMMERCIAL
    SAMPLE, OTHER, and SALE OF GOODS — the same six categories as karrio's
    ``CustomsContentType`` under different names. Both vocabularies are
    accepted, so ``merchandise`` and ``sale of goods`` both resolve to
    ``SALE OF GOODS``; resolution ignores case and whitespace. The swagger
    types categoryType as a free string validated server-side, so a value
    outside both vocabularies is returned verbatim rather than rejected or
    coerced.
    """

    VOCABULARY = (
        ("DOCUMENTS", "DOCUMENT"),
        ("GIFT", "GIFT"),
        ("SAMPLE", "COMMERCIAL SAMPLE"),
        ("MERCHANDISE", "SALE OF GOODS"),
        ("RETURN_MERCHANDISE", "RETURNED GOODS"),
        ("OTHER", "OTHER"),
    )

    MAPPING = {
        key: postnord_value
        for karrio_value, postnord_value in VOCABULARY
        for key in {karrio_value.casefold(), postnord_value.casefold()}
    }

    @classmethod
    def lookup(cls, content_type: typing.Optional[str]) -> typing.Optional[str]:
        return cls.MAPPING.get(
            " ".join((content_type or "").casefold().split()), content_type
        )


# Booking freeText usage code carrying the recipient's door/access code;
# PostNord prints it as "Ref 2" on the label (PostNord General Descriptions:
# "ZDC ... Door code", "Used in RFF for Consignee"). No PostNord source
# enumerates which services accept it, so the value is passed through
# unverified.
ENTRY_CODE_USAGE_CODE = "ZDC"

# Pickup booking freeText usage code carrying the pickup instruction and
# package location. PostNord's guide (https://guide.developer.postnord.com/,
# Booking APIs v3 / Book Pickups): "In the freeText-array it is mandatory to
# set attribute "usageCode" to "ADS" and "text" with pickup instructions."
# The swagger's general freeText.usageCode list does not include ADS.
PICKUP_INSTRUCTION_USAGE_CODE = "ADS"

# 50 chars is generous for door codes and stays within address-line and
# full-name limits; longer values reject the booking before it is sent.
ENTRY_CODE_MAX_LENGTH = 50

# PostNord customs declarations accept at most 13 detailedDescription
# lines per item id (Booking Customs Information documentation). The
# swagger expresses no maxItems, so the documented limit is carried here
# and enforced before submission.
CUSTOMS_DECLARATION_MAX_LINES = 13

# PostNord's declaration structure splits by product group: letters carry a
# CN22 (General Description EDI SE: "Only CN22 shall be used for
# International Letter (UX), Varubrev international (86), PostNord Tracked
# letter (34) and Registered Letter (RR). CN23 shall be decommissioned for
# these services."), International Parcel carries a CN23 (postnord.se: "För
# paketförsändelser, oberoende av värde på ditt innehåll, använder du
# tulletikett CN 23"), and every other service, including ones added later,
# is a parcel product taking a customs invoice. VV (insured value) and AF
# (Danish delivery receipt) are letter-mail variants.
LETTER_SERVICES = frozenset(
    {
        ShippingService.postnord_tracked,
        ShippingService.postnord_tracked_letter,
        ShippingService.postnord_export_letter,
        ShippingService.postnord_varubrev_first_class,
        ShippingService.postnord_expressbrev,
        ShippingService.postnord_rek,
        ShippingService.postnord_rek_retur,
        ShippingService.postnord_rek_extra,
        ShippingService.postnord_rekommanderet_brev,
        ShippingService.postnord_rekommanderet_quickbrev,
        ShippingService.postnord_varde,
        ShippingService.postnord_afleveringsattest,
    }
)
INTERNATIONAL_PARCEL_SERVICE = ShippingService.postnord_postpaket_utrikes


# Same EU VAT area definition as the DHL Freight Sweden connector. The SDK
# EUCountry enum lists Greece under its VAT prefix EL, so the ISO code GR is
# added, and Monaco, which Tullverket treats as EU, is likewise appended.
# Special fiscal territories outside the EU VAT area (Tullverket, EU
# customs and fiscal territories) either carry their own country code (AX,
# IC, GP, GF, MQ, RE, YT), which is absent from EUCountry, or are identified
# by postal-code range within a member state. Northern Ireland is inside
# the EU VAT area for goods and outside it for services; every caller here
# decides customs handling for goods, so its BT postcode area is admitted
# by prefix.
EU_VAT_AREA_COUNTRIES: typing.FrozenSet[str] = frozenset(
    [*(country.name for country in units.EUCountry), "GR", "MC"]
)
NON_EU_VAT_POSTAL_RANGES: typing.Tuple[typing.Tuple[str, int, int], ...] = (
    ("FI", 22000, 22999),  # Åland
    ("ES", 35000, 35999),  # Canary Islands (Las Palmas)
    ("ES", 38000, 38999),  # Canary Islands (Santa Cruz de Tenerife)
    ("ES", 51000, 51999),  # Ceuta
    ("ES", 52000, 52999),  # Melilla
    ("DE", 78266, 78266),  # Büsingen
    ("DE", 27498, 27498),  # Heligoland
    ("GR", 63086, 63086),  # Mount Athos
    ("IT", 23041, 23041),  # Livigno
    ("IT", 22061, 22061),  # Campione d'Italia
    ("FR", 97000, 97999),  # French overseas departments and collectivities
    ("DK", 3800, 3999),  # Faroe Islands and Greenland
    ("FR", 98600, 98899),  # Wallis and Futuna, French Polynesia, New Caledonia
    ("EL", 63086, 63086),  # Mount Athos under Greece's VAT prefix
)
EU_VAT_POSTAL_PREFIXES: typing.Tuple[typing.Tuple[str, str], ...] = (
    ("GB", "BT"),  # Northern Ireland
)
NUMERIC_POSTAL_TERRITORY_PARENTS: typing.Dict[str, str] = {
    "AX": "FI",  # Åland
    "FO": "DK",  # Faroe Islands
    "GL": "DK",  # Greenland
    "IC": "ES",  # Canary Islands
    "EA": "ES",  # Ceuta and Melilla
}
NON_EU_VAT_POSTAL_TERRITORY_PREFIXES: typing.Tuple[typing.Tuple[str, str], ...] = (
    ("DK", "FO"),  # Faroe Islands
    ("DK", "GL"),  # Greenland
)
NON_EU_VAT_POSTAL_CODE_LENGTHS: typing.Tuple[typing.Tuple[str, int], ...] = (
    ("DK", 3),  # Faroe Islands
)
# Leading letters of United Kingdom postcodes, never removed as a leading code.
UK_POSTCODE_AREA_CODES: typing.FrozenSet[str] = frozenset({"JE", "GY", "IM", "BT"})

# Warning code shared with the DHL Freight Sweden connector.
CUSTOMS_OMITTED_INTRA_EU = "customs_omitted_intra_eu"


def to_flag(value: typing.Any) -> bool:
    """Read a boolean option that may arrive as a string such as ``"false"``."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")

    return bool(value)


# Warning for a CN22 booking whose returned label does not classify as the
# shipping label composed with the CN22.
POSTNORD_UNEXPECTED_LABEL_COMPOSITION = "postnord_unexpected_label_composition"

# Warning for a customs booking whose server-declared printoutComposition
# disagrees with the document kinds its customs branch composes.
POSTNORD_PRINTOUT_COMPOSITION_MISMATCH = "postnord_printout_composition_mismatch"


def in_eu_vat_area(
    country_code: typing.Optional[str],
    postal_code: typing.Optional[str],
) -> bool:
    """Whether an address lies inside the EU VAT area for goods.

    The postal code is upper-cased and trimmed, loses a leading code from
    ``_postal_prefix_codes`` followed by a hyphen, whitespace, or (except for
    ``GB``) a digit, and loses its spaces; the ranges and the inclusion
    prefixes are compared against the result. A removed code listed in
    ``NON_EU_VAT_POSTAL_TERRITORY_PREFIXES``, or a purely numeric code whose
    digit count ``NON_EU_VAT_POSTAL_CODE_LENGTHS`` lists, places the address
    outside.
    """
    country = (country_code or "").upper()
    prefix_code, postal = _split_postal_code(country, postal_code)
    postal_number = int(postal) if postal.isdigit() else None

    inside_member_state = country in EU_VAT_AREA_COUNTRIES and not (
        any(
            country == range_country
            and postal_number is not None
            and low <= postal_number <= high
            for range_country, low, high in NON_EU_VAT_POSTAL_RANGES
        )
        or (country, prefix_code) in NON_EU_VAT_POSTAL_TERRITORY_PREFIXES
        or (
            postal_number is not None
            and (country, len(postal)) in NON_EU_VAT_POSTAL_CODE_LENGTHS
        )
    )
    return inside_member_state or any(
        country == prefix_country and postal.startswith(prefix)
        for prefix_country, prefix in EU_VAT_POSTAL_PREFIXES
    )


def _postal_prefix_codes(country: str) -> typing.Tuple[str, ...]:
    """The country's own code and its numeric-postal territories' codes, minus UK postcode areas."""
    territories = (
        territory
        for territory, parent in NUMERIC_POSTAL_TERRITORY_PARENTS.items()
        if parent == country
    )
    return tuple(
        code
        for code in (country, *territories)
        if code and code not in UK_POSTCODE_AREA_CODES
    )


def _split_postal_code(
    country: str, postal_code: typing.Optional[str]
) -> typing.Tuple[typing.Optional[str], str]:
    """The removed leading code, if any, and the normalized postal code."""
    postal = str(postal_code or "").strip().upper()
    for code in _postal_prefix_codes(country):
        separator = r"[\s-]+" if code == "GB" else r"[\s-]+|(?=\d)"
        prefix = re.match(rf"{re.escape(code)}(?:{separator})", postal)
        if prefix:
            return code, postal[prefix.end():].replace(" ", "")
    return None, postal.replace(" ", "")


class CustomsStructure(lib.StrEnum):
    """Booking customs branch, named by its ``shipmentCustomsv2`` element."""

    cn22 = "customsDeclarationCN22"
    cn23 = "customsDeclarationCN23"
    customs_invoice = "customsInvoice"


class CustomsInvoiceType(lib.StrEnum):
    """``customsInvoice.type``; selected literally by ``commercial_invoice``."""

    commercial = "COMMERCIAL"
    proforma = "PROFORMA"


class CustomsDeclarationType(lib.StrEnum):
    """``customsInvoice.declarationType`` values used by the connector."""

    invoice_export_declaration = "invoiceExportDeclaration"


class ExportReason(lib.StrEnum):
    """``invoice.reasonForExportation`` procedure codes.

    Source: Booking APIs 3.5.29.1.
    """

    permanent_export = "1000"


def customs_structure(basic_service_code: str) -> CustomsStructure:
    """Select the booking customs branch for a basicServiceCode."""
    if basic_service_code in LETTER_SERVICES:
        return CustomsStructure.cn22

    if basic_service_code == INTERNATIONAL_PARCEL_SERVICE:
        return CustomsStructure.cn23

    return CustomsStructure.customs_invoice


# The document kinds PostNord composes into a booking's label printout per
# customs branch, the vocabulary of the printoutComposition the booking
# response declares (captures: {label, cn22} on the letter bookings,
# {label, cn23} on the 2026-10-19 test-mode International Parcel booking,
# {label, customsInvoice} on the 2026-09-25 parcel booking).
COMPOSED_KINDS_BY_CUSTOMS_STRUCTURE: typing.Mapping[
    CustomsStructure, typing.FrozenSet[str]
] = {
    CustomsStructure.cn22: frozenset({"label", "cn22"}),
    CustomsStructure.cn23: frozenset({"label", "cn23"}),
    CustomsStructure.customs_invoice: frozenset({"label", "customsInvoice"}),
}


def enforce_customs_declaration_lines(
    lines: int, field: str, item_id: typing.Optional[str] = None
) -> None:
    """Raise a FieldError when a declaration exceeds the customs line limit.

    One guard shared by the booking embedding and the post-booking
    declaration proxy so the two enforcement points cannot drift. The
    booking path names the customs field (no PostNord item id exists
    before allocation); the proxy path additionally names the
    caller-supplied item id.
    """
    if lines <= CUSTOMS_DECLARATION_MAX_LINES:
        return

    explanation = (
        f"{field} exceeds the {CUSTOMS_DECLARATION_MAX_LINES}-line "
        "customs declaration limit"
    )
    if item_id is not None:
        explanation = f"{explanation} for item {item_id}"

    raise lib.exceptions.FieldError({field: explanation})


def resolve_eori_number(
    options: units.CustomsOptions, shipper: units.ComputedAddress
) -> typing.Optional[str]:
    """Resolve the sender EORI from customs options, address second.

    ``customs.options.eori_number`` wins when present; otherwise the
    shipper's ``state_tax_id`` is used as the EORI so a booking whose
    identifiers live on the party address still satisfies PostNord's
    registration-number rule (SACUS-BR-24062502). The federal tax
    identifier is not considered: it is reserved for the customs invoice's
    VAT number. One resolution shared by the CN22 and CN23 branches, the
    customs invoice branch, and the declaration registration guard so
    precedence cannot drift between them.
    """
    return options.eori_number.state or shipper.state_tax_id or None


def enforce_declaration_registration_numbers(
    options: units.CustomsOptions, shipper: units.ComputedAddress
) -> None:
    """Raise a FieldError when a declaration carries none of EORI, VOEC, IOSS.

    PostNord rejects such a declaration with SACUS-BR-24062502 ("Customs
    CN22/CN23 should have either EORI, VOEC, IOSS"), observed live. The
    sandbox did not apply the rule to customs invoices, so this guard is
    scoped to the CN22 and CN23 branches. The EORI check accepts the
    shipper's state tax identifier as a fallback (``resolve_eori_number``);
    VOEC and IOSS have no address field that could carry them.
    """
    if any(
        options[key].state for key in CustomsOption.__members__
    ) or resolve_eori_number(options, shipper):
        return

    raise lib.exceptions.FieldError(
        {
            "customs.options": (
                "a customs declaration requires at least one of "
                "eori_number, voec_number, or ioss_number, "
                "or a shipper state_tax_id to use as the EORI"
            )
        }
    )


def enforce_customs_line_content(commodities: typing.List[models.Commodity]) -> None:
    """Raise a FieldError when a customs line would carry no goods description.

    Every CN22, CN23, and customs invoice line sends ``content`` from the
    commodity title, or its description when the title is empty;
    Booking APIs 3.5.29.1 requires ``content`` with minLength 1 on every
    customs line object. All offending commodities are named at once.
    """
    missing = [
        index
        for index, commodity in enumerate(commodities)
        if not (commodity.title or commodity.description)
    ]
    if missing:
        raise lib.exceptions.FieldError(
            {
                f"customs.commodities[{index}].title": (
                    "PostNord requires a title or description for each customs line"
                )
                for index in missing
            }
        )


def hs_tariff_number_errors(
    lines: typing.Iterable, line_field: str, attribute: str = "hs_code"
) -> typing.Dict[str, str]:
    """Field errors for HS tariff numbers that are present but malformed.

    PostNord requires at least six digits with no spaces (the NVIT regime
    under NCTS phase 5); the booking swagger states no pattern constraint
    and its example is bare digits ("33040000"). A value that is present
    must therefore be all digits and at least six characters long. Absent
    values are not errors here: the customs invoice branch rejects
    absence through its own required-field checks, and the CN22 and CN23
    branches send no ``hsTariffNumber`` element for them. ``attribute``
    reads the commodity's ``hs_code`` on the booking paths and the wire
    ``hsTariffNumber`` on the declaration proxy.
    """
    return {
        f"{line_field}[{index}].{attribute}": (
            "HS tariff number must be at least six digits "
            "with no spaces or separators"
        )
        for index, line in enumerate(lines)
        if getattr(line, attribute)
        and not re.fullmatch(r"\d{6,}", getattr(line, attribute))
    }


def enforce_hs_tariff_numbers(
    lines: typing.Iterable, line_field: str, attribute: str = "hs_code"
) -> None:
    """Raise a FieldError when a sent HS tariff number is malformed.

    One guard shared by the CN22 and CN23 booking builders and the
    post-booking declaration proxy; the customs invoice builder merges
    ``hs_tariff_number_errors`` into its collected field errors instead.
    All offending lines are named at once.
    """
    errors = hs_tariff_number_errors(lines, line_field, attribute)
    if errors:
        raise lib.exceptions.FieldError(
            {field: message for field, message in errors.items()}
        )


def enforce_customs_option_placement(options: dict) -> None:
    """Raise a FieldError when customs option keys sit in shipment options.

    Shipment-level option keys unknown to the booking options enum are
    dropped silently by the typed-options helper, so a registration number
    sent under ``options`` instead of ``customs.options`` never reaches the
    CN22 branch and PostNord rejects the booking (SACUS-BR-24062502 wants
    EORI, VOEC, or IOSS). Only truthy values reject: an empty value sends
    nothing under either placement.
    """
    misplaced = [
        key for key in CustomsOption.__members__ if (options or {}).get(key)
    ]
    if misplaced:
        raise lib.exceptions.FieldError(
            {
                f"options.{key}": (
                    "customs registration number; send it under customs.options"
                )
                for key in misplaced
            }
        )


def shipping_options_initializer(
    options: dict,
    package_options: units.ShippingOptions = None,
) -> units.ShippingOptions:
    """Apply default values to the given options."""

    if package_options is not None:
        options.update(package_options.content)

    def items_filter(key: str) -> bool:
        return key in ShippingOption  # type: ignore

    return units.ShippingOptions(options, ShippingOption, items_filter=items_filter)


class ServicePointType(lib.StrEnum):
    """PostNord Service Points v5 ``typeId`` values.

    Values are the documented service-point typeIds from the
    ``servicepoints-v5`` spec (``/v5/servicepoints/nearest/byaddress``
    ``typeId`` parameter). Used as a comma-separated filter on the lookup.
    """

    parcel_box = "2"
    cancelled_dk = "4"
    pakkeshop_med_salg_dk = "6"
    letter_office_se = "22"
    business_centre_se = "24"
    servicepoint_se = "25"
    servicepoint_no = "37"
    servicepoint_fi = "38"
    pakkeshop_dk = "44"
    collect_in_store = "51"
    delivery_office_se = "54"
    servicepoint_europe = "61"
    terminal_pickup_se = "73"
    letter_terminal_drop_off_se = "74"


class ServicePointContext(lib.StrEnum):
    """PostNord Service Points v5 ``context`` values.

    A context defines which kinds of service points the lookup returns
    (``context`` parameter on the nearest-servicepoints operations).
    """

    optional_service_point = "optionalservicepoint"
    early_collect = "earlycollect"
    labelless = "labelless"
    saturday_delivery = "saturdaydelivery"
    mypack_small = "mypacksmall"
    all = "all"


# Booking-time service point code resolution (postnord_service_point_code).
# The implicit lookup anchors on the recipient address (context
# optionalservicepoint) and resolves the code only against the ten nearest
# points — a farther deliberate choice books through the six explicit
# options. The gate is the product the addon model belongs to: MyPack
# Collect (19), whose official sample pairs the chosen point with A7.
SERVICE_POINT_CODE_SERVICE = ShippingService.postnord_mypack_collect.value
SERVICE_POINT_CODE_WINDOW_SIZE = 10
SERVICE_POINT_CODE_CONTEXT = ServicePointContext.optional_service_point.value
# The lookup's typeId filter per recipient country. Service Points v5
# validates typeId per country and refuses the whole query when any id is
# invalid for it, so each set holds only ids PostNord accepts for that
# country and that return pickup points; a country absent here is refused
# at build time rather than sent a set it may reject.
SERVICE_POINT_CODE_TYPE_IDS: typing.Mapping[str, str] = types.MappingProxyType(
    {
        "SE": "25,54,2",
        "DK": "6,44,2",
        "FI": "38,2",
        "NO": "37,2",
    }
)
SERVICE_POINT_CODE_NOT_FOUND = "SERVICE_POINT_CODE_NOT_FOUND"
SERVICE_POINT_NOT_FOUND = "SERVICE_POINT_NOT_FOUND"


class TrackingStatus(lib.Enum):
    """Maps PostNord Track & Trace v7 ``ItemStatus`` values to Karrio statuses.

    The v7 ``findByIdentifier`` response carries an ``ItemStatus`` enum on each
    item (``status``/``eventStatus``). These 13 values are normalized to
    ``karrio.core.units.TrackerStatus`` names; unmapped/``OTHER`` values fall
    back to ``in_transit`` at the call site. ``CREATED`` and ``INFORMED`` precede
    any carrier scan of the item, so they map to ``pending``.
    """

    pending = ["CREATED", "INFORMED"]
    delivered = ["DELIVERED"]
    in_transit = ["EN_ROUTE", "OTHER"]
    ready_for_pickup = ["AVAILABLE_FOR_DELIVERY", "AVAILABLE_FOR_DELIVERY_PAR_LOC"]
    delivery_delayed = ["DELAYED", "EXPECTED_DELAY"]
    delivery_failed = ["DELIVERY_IMPOSSIBLE", "DELIVERY_REFUSED"]
    return_to_sender = ["RETURNED"]
    on_hold = ["STOPPED"]


# PostNord publishes no live money-rate API; prices are per-merchant contract
# rates supplied server-side via Karrio's RateSheet. These defaults seed the
# rate-sheet catalog with the carrier's service levels and zones; the rate=0.0
# placeholders are overridden by the merchant's negotiated prices at runtime.
DEFAULT_SERVICES: typing.List[models.ServiceLevel] = [
    models.ServiceLevel(
        service_name="PostNord MyPack Home",
        service_code="postnord_mypack_home",
        carrier_service_code="17",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Parcel",
        service_code="postnord_parcel",
        carrier_service_code="18",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord MyPack Collect",
        service_code="postnord_mypack_collect",
        carrier_service_code="19",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "DK", "FI"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Return Pickup",
        service_code="postnord_return_pickup",
        carrier_service_code="20",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Pallet",
        service_code="postnord_pallet",
        carrier_service_code="52",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=True,
        zones=[
            models.ServiceZone(
                label="Nordic",
                rate=0.0,
                country_codes=["SE", "NO", "DK", "FI"],
            )
        ],
    ),
    models.ServiceLevel(
        service_name="PostNord Postpaket Utrikes",
        service_code="postnord_postpaket_utrikes",
        carrier_service_code="91",
        currency="SEK",
        transit_days=5,
        domicile=False,
        international=True,
        zones=[models.ServiceZone(label="International", rate=0.0)],
    ),
    # Parcel & freight services.
    models.ServiceLevel(
        service_name="PostNord Home Small",
        service_code="postnord_home_small",
        carrier_service_code="11",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Sweden/Norway", rate=0.0, country_codes=["SE", "NO"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Return",
        service_code="postnord_return",
        carrier_service_code="24",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "DK", "FI"])],
    ),
    models.ServiceLevel(
        service_name="PostNord MyPack Home Small",
        service_code="postnord_mypack_home_small",
        carrier_service_code="30",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "DK"])],
    ),
    models.ServiceLevel(
        service_name="PostNord MyPack Home",
        service_code="postnord_mypack_home_no",
        carrier_service_code="32",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Norway", rate=0.0, country_codes=["NO"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Tompallsdistribution",
        service_code="postnord_tompallsdistribution",
        carrier_service_code="37",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord InNight",
        service_code="postnord_innight",
        carrier_service_code="48",
        currency="SEK",
        transit_days=1,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "DK", "FI"])],
    ),
    models.ServiceLevel(
        service_name="PostNord InNight Reverse",
        service_code="postnord_innight_reverse",
        carrier_service_code="49",
        currency="SEK",
        transit_days=1,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "FI"])],
    ),
    models.ServiceLevel(
        service_name="Företagspaket Comeback",
        service_code="postnord_foretagspaket_comeback",
        carrier_service_code="51",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PALL.ETT Special",
        service_code="postnord_pallett_special",
        carrier_service_code="53",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Parcel Special",
        service_code="postnord_parcel_special",
        carrier_service_code="57",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "DK", "FI", "NO"])],
    ),
    models.ServiceLevel(
        service_name="Retail Delivery",
        service_code="postnord_retail_delivery",
        carrier_service_code="59",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE", "FI", "NO"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Groupage",
        service_code="postnord_groupage",
        carrier_service_code="83",
        currency="SEK",
        transit_days=3,
        domicile=True,
        international=True,
        zones=[models.ServiceZone(label="Nordic", rate=0.0, country_codes=["SE", "NO", "DK", "FI"])],
    ),
    models.ServiceLevel(
        service_name="Road Freight Europe",
        service_code="postnord_road_freight_europe",
        carrier_service_code="84",
        currency="SEK",
        transit_days=4,
        domicile=False,
        international=True,
        zones=[models.ServiceZone(label="Europe", rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Part Loads",
        service_code="postnord_part_loads",
        carrier_service_code="85",
        currency="SEK",
        transit_days=4,
        domicile=False,
        international=True,
        zones=[models.ServiceZone(label="Nordic/Europe", rate=0.0, country_codes=["SE", "NO", "DK", "FI", "DE"])],
    ),
    # Letter products — rateable but gated (see SERVICE_AVAILABILITY): hidden
    # until the merchant opts in, and export letter is scoped to the Sweden
    # issuer. International, unrestricted zone; rate=0.0 overridden by rate sheet.
    models.ServiceLevel(
        service_name="PostNord Tracked Letter",
        service_code="postnord_tracked_letter",
        carrier_service_code="34",
        currency="SEK",
        transit_days=3,
        domicile=False,
        international=True,
        zones=[models.ServiceZone(label="International", rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Export Letter",
        service_code="postnord_export_letter",
        carrier_service_code="UX",
        currency="SEK",
        transit_days=4,
        domicile=False,
        international=True,
        zones=[models.ServiceZone(label="International", rate=0.0)],
    ),
    # Remaining bookable letter and registered-mail products: no domicile or
    # international flag and an unrestricted zone, so every destination is
    # offered and PostNord's booking API is the gate. Varubrev 1:a Klass is
    # the exception: it is domestic only and scoped to Sweden.
    models.ServiceLevel(
        service_name="PostNord Tracked",
        service_code="postnord_tracked",
        carrier_service_code="04",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Varubrev 1:a Klass",
        service_code="postnord_varubrev_first_class",
        carrier_service_code="86",
        currency="SEK",
        transit_days=2,
        domicile=True,
        international=False,
        zones=[models.ServiceZone(label="Sweden", rate=0.0, country_codes=["SE"])],
    ),
    models.ServiceLevel(
        service_name="PostNord Expressbrev",
        service_code="postnord_expressbrev",
        carrier_service_code="LX",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Rek",
        service_code="postnord_rek",
        carrier_service_code="RR",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Rek Retur",
        service_code="postnord_rek_retur",
        carrier_service_code="RK",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Rek Extra",
        service_code="postnord_rek_extra",
        carrier_service_code="RL",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Rekommanderet Brev",
        service_code="postnord_rekommanderet_brev",
        carrier_service_code="RE",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
    models.ServiceLevel(
        service_name="PostNord Rekommanderet Quickbrev",
        service_code="postnord_rekommanderet_quickbrev",
        carrier_service_code="RQ",
        currency="SEK",
        zones=[models.ServiceZone(rate=0.0)],
    ),
]


class ServiceAvailabilityRule(typing.NamedTuple):
    """Gating rule applied to a rate-catalog ``service_code``.

    ``allowed_issuer_codes`` restricts the service to connections whose
    ``issuer_code`` is one of the given Z-codes (``None`` = any issuer).
    ``required_config`` names a ``ConnectionConfig`` bool option that must be
    enabled for the service to be offered (``None`` = always offered).
    """

    allowed_issuer_codes: typing.Optional[typing.FrozenSet[str]] = None
    required_config: typing.Optional[str] = None


# Services absent from this registry are unconditionally offered, preserving the
# default catalog. Gated entries surface only when their issuer/toggle rule passes.
SERVICE_AVAILABILITY: typing.Dict[str, ServiceAvailabilityRule] = {
    "postnord_tracked_letter": ServiceAvailabilityRule(
        required_config="offer_tracked_letter",
    ),
    "postnord_export_letter": ServiceAvailabilityRule(
        allowed_issuer_codes=frozenset({"Z12"}),
        required_config="offer_export_letter",
    ),
}


def is_service_available(
    service_code: str,
    issuer_code: str,
    connection_config: lib.units.Options,
) -> bool:
    """Return whether a catalog service is offered for this connection.

    A service not listed in ``SERVICE_AVAILABILITY`` is always available. A gated
    service is offered only when the connection's ``issuer_code`` is permitted
    and its required opt-in ``ConnectionConfig`` flag is enabled; a missing flag
    is treated as disabled (fail closed).
    """
    rule = SERVICE_AVAILABILITY.get(service_code)
    if rule is None:
        return True

    if (
        rule.allowed_issuer_codes is not None
        and issuer_code not in rule.allowed_issuer_codes
    ):
        return False

    if rule.required_config is not None:
        option = getattr(connection_config, rule.required_config, None)
        if option is None or not option.state:
            return False

    return True


class PickupService(lib.StrEnum):
    """Pickup booking basicServiceCode values for /v3/pickups.

    PostNord's guide (https://guide.developer.postnord.com/, Booking APIs v3 /
    Book Pickups): "BasicServiceCode should always be set as "0" or for
    Collection Request Pickup "CR"." These are not shipping products, so they
    stay out of ShippingService and DEFAULT_SERVICES.
    """

    postnord_pickup = "0"
    postnord_collection_request = "CR"


# Guide, "Domestic/Nordic Pickup (0)": "Only avaliable pickup from SE, FI and
# DK." A collection request ("CR") from elsewhere requires a consignee party,
# which PickupRequest cannot carry.
PICKUP_COUNTRIES = ["SE", "FI", "DK"]

# Guide: "Supported Package Type Code: Parcel (PC)" for both pickup services.
PICKUP_PACKAGE_TYPE_CODE = "PC"

# Pickup booking response shipment references whose values are the pickup
# window timestamps (ZET earliest, ZLT latest in the guide's 201 example), not
# references identifying the booking.
PICKUP_WINDOW_REFERENCE_TYPES = ["ZET", "ZLT"]


# Booking API /v3/pickups/ids: "Only supports domestic pickups of items in SE,
# DK, FI".
PICKUP_BY_ITEM_ID_COUNTRIES = ["SE", "DK", "FI"]
