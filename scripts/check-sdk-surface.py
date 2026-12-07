"""Exit non-zero unless the installed karrio SDK provides the fork surface this connector needs.

Four capabilities are checked: document stamping (by name), the cn23
declaration kind the label_cn23 seeds stamp under (by value), typed
enum-list connection configs (by behaviour), and a single send per attempt
when sentry_sdk is importable (by behaviour, against a stand-in sentry_sdk
and a failing urlopen, without network).
"""

import sys
import typing

import attr
import karrio.lib as lib
import karrio.references as references
from karrio.core.metadata import PluginMetadata

fields = attr.fields_dict(PluginMetadata)
missing = [
    f"PluginMetadata.{name}"
    for name in ("stamp_seeds", "document_sections")
    if name not in fields
] + [
    f"karrio.lib.{name}"
    for name in (
        "StampSeed",
        "StampPlacement",
        "AnyOf",
        "CustomsComposition",
        "classify_customs_composition",
    )
    if not hasattr(lib, name)
]

missing += [
    failure
    for failure, failed in [
        (
            "karrio.lib.DECLARATION_KINDS including 'cn23'",
            "cn23" not in getattr(lib, "DECLARATION_KINDS", ()),
        ),
        (
            "karrio.lib.COMBINED_DOC_TYPES mapping 'cn23' to 'label_cn23'",
            getattr(lib, "COMBINED_DOC_TYPES", {}).get("cn23") != "label_cn23",
        ),
    ]
    if failed
]


class _Channel(lib.StrEnum):
    sms = "A3"
    email = "A4"


class _Config(lib.Enum):
    channels = lib.OptionEnum("channels", typing.List[_Channel])


def _typed_list_config_failures() -> typing.List[str]:
    if not hasattr(references, "extract_list_item_enum"):
        return ["karrio.references.extract_list_item_enum"]

    config_type = _Config.channels.value.type
    published = (references.parse_type(config_type), references.extract_enum_names(config_type))
    coerced = lib.to_connection_config({"channels": "sms"}, option_type=_Config)["channels"].state
    return [
        failure
        for failure, failed in [
            (
                f"a typed list config publishes ('list', ['sms', 'email']), got {published}",
                published != ("list", ["sms", "email"]),
            ),
            (
                f"a typed list config coerces 'sms' to ['sms'], got {coerced!r}",
                coerced != ["sms"],
            ),
        ]
        if failed
    ]


class _FakeSpan:
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def set_data(self, key, value):
        pass


def _single_send_failures() -> typing.List[str]:
    """Count real sends per failed request while a stand-in sentry_sdk is importable."""
    import email.message
    import io
    import types
    import urllib.error

    import karrio.core.utils.helpers as helpers

    fake_sentry = types.ModuleType("sentry_sdk")
    fake_sentry.start_span = lambda **kwargs: _FakeSpan()

    def http_500():
        return urllib.error.HTTPError(
            "http://sdk-check.invalid/", 500, "Internal Server Error",
            email.message.Message(), io.BytesIO(b"{}"),
        )

    cases = [
        ("an HTTP 500", http_500, lambda send: send(on_error=lambda error: "{}")),
        ("a timeout", lambda: TimeoutError("timed out"), lambda send: send()),
    ]
    senders = [
        ("karrio.lib.request", helpers.request),
        ("karrio.lib.request_with_response", helpers.request_with_response),
    ]

    saved_sentry = sys.modules.get("sentry_sdk")
    saved_urlopen = helpers.urlopen
    sys.modules["sentry_sdk"] = fake_sentry
    failures = []
    try:
        for sender_name, sender in senders:
            for case_name, make_error, call in cases:
                sends = []

                def failing_urlopen(*args, _make_error=make_error, **kwargs):
                    sends.append(args)
                    raise _make_error()

                helpers.urlopen = failing_urlopen
                try:
                    call(
                        lambda **kwargs: sender(
                            url="http://sdk-check.invalid/",
                            data="{}",
                            method="POST",
                            max_retries=0,
                            **kwargs,
                        )
                    )
                except TimeoutError:
                    pass
                if len(sends) != 1:
                    failures.append(
                        f"{sender_name} with max_retries=0 sent the request {len(sends)} "
                        f"times after {case_name} while sentry_sdk was importable (expected 1)"
                    )
    finally:
        helpers.urlopen = saved_urlopen
        if saved_sentry is None:
            sys.modules.pop("sentry_sdk", None)
        else:
            sys.modules["sentry_sdk"] = saved_sentry
    return failures


missing += _typed_list_config_failures()
missing += _single_send_failures()
if missing:
    sys.exit(
        "The installed Joaqim/karrio SDK lacks the fork surface "
        "this connector needs: " + "; ".join(missing)
    )
