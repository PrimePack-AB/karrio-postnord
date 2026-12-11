"""Offline checks on the sandbox evidence fixtures.

The fixtures back the sandbox citations in the probe notes
(docs/notes/sandbox/cn23-composition-sandbox-probe.md, for P8
docs/notes/sandbox/phone-number-policy-sandbox-probe.md, and for the P9
typeId lookups docs/notes/sandbox/service-point-type-id-sandbox-probe.md):
each is a copy
of a capture file named by the manifest, byte-identical except where the
customer number or application id was replaced by its placeholder. The
responses and the manifest are committed under fixtures/sandbox/; the
printouts are PostNord content and stay in the local fixture directory
(``local_fixtures``), so the checks that read them skip without it. These
tests pin that identity through the manifest's recorded sha256 values,
tie the manifest's source shas back to the notes' capture tables, and
keep every fixture free of apikey-shaped runs using the sandbox harness
redactor's exemption semantics, mirrored here so the offline suite
stands alone of sandbox_tests.
"""

import hashlib
import json
import pathlib
import re
import subprocess
import typing
import unittest

from postnord import local_fixtures

FIXTURES_ROOT = pathlib.Path(__file__).parent / "fixtures"
FIXTURE_DIR = FIXTURES_ROOT / "sandbox"
MANIFEST_PATH = FIXTURE_DIR / "manifest.json"
NOTES_DIR = pathlib.Path(__file__).resolve().parents[2] / "docs" / "notes" / "sandbox"
PROBE_NOTE = NOTES_DIR / "cn23-composition-sandbox-probe.md"
PROBE_NOTES = (
    PROBE_NOTE,
    NOTES_DIR / "phone-number-policy-sandbox-probe.md",
    NOTES_DIR / "service-point-type-id-sandbox-probe.md",
    NOTES_DIR / "service-point-auto-select-sandbox-probe.md",
)
TYPE_ID_CASES = ("4", "6", "24", "25", "37", "38", "44", "46", "54", "61", "2", "full", "reduced")
NOTE_ROW = re.compile(
    r"^\| (\d{8}T\d{6}Z) \| `([^`]+)` \| `([0-9a-f]{64})` \|$", re.MULTILINE
)
# The harness redactor's exemptions, mirrored: artifact-id keys retain any
# identifier run, and sha256 keys retain only digest-shaped values. The
# digest rule widens the harness's exact "sha256" key by suffix so the
# manifest's source_sha256 keys admit their digests; both admit only
# 64-lowercase-hex values, which no 32-character apikey is.
ARTIFACT_ID_KEYS = frozenset(
    {"printid", "print_id", "bookingid", "booking_id", "itemids", "item_ids", "id"}
)
APIKEY_RUN = re.compile(r"[A-Za-z0-9]{32,}")
SHA256 = re.compile(r"[0-9a-f]{64}")
APIKEY_RUN_BYTES = re.compile(rb"[A-Za-z0-9]{32,}")
PDF_TRAILER_ID = re.compile(rb"/ID\s*\[<([A-Fa-f0-9]{32})>\s*<([A-Fa-f0-9]{32})>\]")
PDF_PAGE = re.compile(rb"/Type\s*/Page[^s]")
# A PostNord document in a fixture shows as a long base64 run, as raw PDF or
# ZPL, or as base64 of a PDF header (JVBERi0 decodes to "%PDF-").
DOCUMENT_SIGNS = (
    (re.compile(rb"[A-Za-z0-9+/]{200,}"), "a base64 run of 200+ characters"),
    (re.compile(rb"%PDF"), "a raw PDF header"),
    (re.compile(rb"\^XA"), "a raw ZPL format start"),
    (re.compile(rb"JVBERi0"), "a base64 PDF header"),
)
KINDS = ("response.parsed", "printout")
EXPECTED_SEGMENTS = {
    "p1_cn23_gateway": {"response.parsed", "printout"},
    "p2_invoice_gateway": {"response.parsed"},
    "p3_no_customs_raw-18": {"response.parsed"},
    "p3_no_customs_raw-91": {"response.parsed"},
    "p5_no_customs_with_application_raw": {"response.parsed", "printout"},
    "p4_byid_fetch_raw": {"response.parsed"},
    "p6_cn23_standalone_gateway": {"response.parsed"},
    "p7_label_size_small_zpl": {"response.parsed"},
    "p7_label_size_small_pdf": {"response.parsed"},
    "p7_label_size_ste_pdf": {"response.parsed"},
    "p7_label_size_ste_zpl": {"response.parsed"},
    "p8_phone_policy_17_always": {"response.parsed"},
    "p8_phone_policy_17_omit": {"response.parsed"},
    "p8_phone_policy_18_omit": {"response.parsed"},
    "p8_phone_policy_18_no_consignee_phone": {"response.parsed"},
    **{
        f"p9_type_id_{prefix}{case}": {"response.parsed"}
        for prefix in ("", "dk_", "fi_", "no_")
        for case in TYPE_ID_CASES
    },
    "p9_service_point_code": {"response.parsed"},
    "p10_service_point_auto_select": {"response.parsed"},
}


def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def fixture_path(entry: dict) -> pathlib.Path:
    """A response under fixtures/sandbox/, a printout in the local directory."""
    if entry["kind"] == "printout":
        return local_fixtures.path(f"sandbox/{entry['fixture']}")
    return FIXTURE_DIR / entry["fixture"]


def note_capture_table() -> typing.Dict[typing.Tuple[str, str], str]:
    """The probe notes' capture tables as {(run, file): sha256}."""
    return {
        (run, file): sha
        for note in PROBE_NOTES
        for run, file, sha in NOTE_ROW.findall(note.read_text())
    }


def unexplained_runs(
    value: typing.Any, parent: str = "", path: str = "$"
) -> typing.List[typing.Tuple[str, str]]:
    """(path, run) pairs the redaction exemptions cannot explain."""
    found: typing.List[typing.Tuple[str, str]] = []
    if isinstance(value, dict):
        for key, entry in value.items():
            found.extend(unexplained_runs(entry, str(key), f"{path}.{key}"))
    elif isinstance(value, list):
        for index, entry in enumerate(value):
            found.extend(unexplained_runs(entry, parent, f"{path}[{index}]"))
    elif isinstance(value, str) and parent.lower() not in ARTIFACT_ID_KEYS:
        for run in APIKEY_RUN.findall(value):
            if not (parent.lower().endswith("sha256") and SHA256.fullmatch(run)):
                found.append((path, run))
    return found


def pdf_runs_outside_the_trailer_ids(raw: bytes) -> typing.List[str]:
    """32-character runs in a printout that are not trailer /ID values."""
    trailer_ids = {
        value.decode("ascii")
        for pair in PDF_TRAILER_ID.findall(raw)
        for value in pair
    }
    return sorted(
        {
            run.decode("ascii", "replace")
            for run in APIKEY_RUN_BYTES.findall(raw)
        }
        - trailer_ids
    )


class TestSandboxEvidenceManifest(unittest.TestCase):
    def test_manifest_lists_the_committed_responses_and_the_local_printouts(self):
        committed = sorted(
            path.name
            for path in FIXTURE_DIR.iterdir()
            if path.name != "manifest.json" and path.suffix != ".pdf"
        )
        entries = manifest()["fixtures"]
        responses = sorted(e["fixture"] for e in entries if e["kind"] != "printout")
        printouts = sorted(
            f"sandbox/{e['fixture']}" for e in entries if e["kind"] == "printout"
        )
        self.assertEqual(responses, committed)
        self.assertEqual(
            printouts,
            sorted(name for name in local_fixtures.FILES if name.startswith("sandbox/")),
        )

    def test_manifest_provenance_fields(self):
        document = manifest()
        self.assertTrue(document["generator"].endswith("sandbox_tests/postnord/evidence.py"))
        self.assertTrue(document["probe_note"].endswith("cn23-composition-sandbox-probe.md"))
        self.assertTrue(pathlib.Path(document["probe_note"]).is_file())
        self.assertIn("karrio-postnord/sandbox", document["capture_root"])
        self.assertTrue(document["redaction_policy"])
        for entry in document["fixtures"]:
            if "probe_note" in entry:
                with self.subTest(fixture=entry["fixture"]):
                    self.assertTrue(
                        (NOTES_DIR.parents[2] / entry["probe_note"]).is_file()
                    )

    def _assert_recorded_shas(self, entries: typing.List[dict]):
        for entry in entries:
            with self.subTest(fixture=entry["fixture"]):
                digest = hashlib.sha256(fixture_path(entry).read_bytes()).hexdigest()
                self.assertEqual(digest, entry["sha256"])
                if entry["byte_identical"]:
                    self.assertEqual(digest, entry["source_sha256"])

    def test_every_response_matches_its_recorded_sha(self):
        self._assert_recorded_shas(
            [e for e in manifest()["fixtures"] if e["kind"] != "printout"]
        )

    @local_fixtures.required
    def test_every_local_printout_matches_its_recorded_sha(self):
        self._assert_recorded_shas(
            [e for e in manifest()["fixtures"] if e["kind"] == "printout"]
        )

    def test_source_shas_match_the_probe_note_capture_table(self):
        table = note_capture_table()
        pinned = 0
        for entry in manifest()["fixtures"]:
            if not entry["byte_identical"]:
                continue
            source = (entry["source_run"], entry["source_file"])
            with self.subTest(fixture=entry["fixture"]):
                self.assertIn(source, table)
                self.assertEqual(entry["source_sha256"], table[source])
                pinned += 1
        # every byte-identical fixture, the printouts included, is pinned
        self.assertEqual(pinned, 70)

    def test_redacted_fixtures_record_no_source_digest(self):
        table = note_capture_table()
        redacted = [e for e in manifest()["fixtures"] if not e["byte_identical"]]
        self.assertEqual(
            sorted(e["fixture"] for e in redacted),
            ["p2-invoice-gateway.response.json", "p3-no-customs-raw-18.response.json"],
        )
        for entry in redacted:
            with self.subTest(fixture=entry["fixture"]):
                self.assertIsNone(entry["source_sha256"])
                self.assertNotIn((entry["source_run"], entry["source_file"]), table)
                self.assertIn(b"20000000", fixture_path(entry).read_bytes())

    def test_fixture_set_covers_the_probe_rounds(self):
        kinds_by_segment: typing.Dict[str, typing.Set[str]] = {}
        for entry in manifest()["fixtures"]:
            self.assertIn(entry["kind"], KINDS)
            self.assertEqual(
                entry["fixture"].endswith(".pdf"),
                entry["kind"] == "printout",
            )
            kinds_by_segment.setdefault(entry["segment"], set()).add(entry["kind"])
        self.assertEqual(kinds_by_segment, EXPECTED_SEGMENTS)


def tracked_fixture_files() -> typing.List[pathlib.Path]:
    """The git-tracked files under tests/postnord/fixtures/.

    Outside a git checkout every file there is checked except the
    gitignored local printout copies (*.pdf, *.zpl).
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "."],
            cwd=FIXTURES_ROOT,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return sorted(
            path
            for path in FIXTURES_ROOT.rglob("*")
            if path.is_file() and path.suffix not in (".pdf", ".zpl")
        )
    return sorted(
        FIXTURES_ROOT / name.decode() for name in listed.split(b"\0") if name
    )


def document_signs(raw: bytes) -> typing.List[str]:
    """What in ``raw`` looks like a PostNord document."""
    return [label for pattern, label in DOCUMENT_SIGNS if pattern.search(raw)]


class TestNoVendoredDocuments(unittest.TestCase):
    """No tracked fixture carries a document PostNord returned (GTC clause 6).

    The harness replaces printout data with a digest placeholder before a
    capture is written; this guards the committed side of that rule.
    """

    def test_no_tracked_fixture_carries_a_postnord_document(self):
        files = tracked_fixture_files()
        self.assertTrue(files)
        for path in files:
            with self.subTest(fixture=str(path.relative_to(FIXTURES_ROOT))):
                self.assertEqual(document_signs(path.read_bytes()), [])

    def test_document_signs_flag_each_shape(self):
        self.assertEqual(
            document_signs(b'{"data": "' + b"QUJD" * 60 + b'"}'),
            ["a base64 run of 200+ characters"],
        )
        self.assertEqual(document_signs(b"%PDF-1.4"), ["a raw PDF header"])
        self.assertEqual(document_signs(b"^XA^FO50,50^XZ"), ["a raw ZPL format start"])
        self.assertEqual(document_signs(b'"data": "JVBERi0xLjQ="'), ["a base64 PDF header"])
        self.assertEqual(
            document_signs(b'{"sha256": ["' + b"a" * 64 + b'"]}'), []
        )


class TestSandboxEvidenceSecrets(unittest.TestCase):
    def test_no_json_fixture_carries_an_unexplained_run(self):
        for path in sorted(FIXTURE_DIR.glob("*.json")):
            with self.subTest(fixture=path.name):
                self.assertEqual(unexplained_runs(json.loads(path.read_text())), [])

    @local_fixtures.required
    def test_printout_runs_are_trailer_id_values_only(self):
        printouts = 0
        for entry in manifest()["fixtures"]:
            if entry["kind"] != "printout":
                continue
            printouts += 1
            raw = fixture_path(entry).read_bytes()
            with self.subTest(fixture=entry["fixture"]):
                self.assertEqual(pdf_runs_outside_the_trailer_ids(raw), [])
        self.assertEqual(printouts, 2)

    def test_apikey_scan_flags_planted_runs(self):
        keylike = "z9Y8x7W6v5U4t3S2r1Q0p9O8n7M6l5K4"
        self.assertEqual(
            unexplained_runs(dict(value=keylike, note=f"id {keylike}")),
            [("$.value", keylike), ("$.note", keylike)],
        )

    def test_apikey_scan_exempts_only_the_redactor_semantics(self):
        keylike = "z9Y8x7W6v5U4t3S2r1Q0p9O8n7M6l5K4"
        digest = "0123456789abcdef" * 4
        artifact = dict(
            printId=keylike,
            ids=[dict(id=keylike)],
            sha256=[digest],
            source_sha256=digest,
        )
        self.assertEqual(unexplained_runs(artifact), [])
        # an apikey-shaped value under a digest key is not digest-shaped
        self.assertEqual(
            unexplained_runs(dict(sha256=keylike)), [("$.sha256", keylike)]
        )

    @local_fixtures.required
    def test_printout_page_counts_match_the_manifest(self):
        for entry in manifest()["fixtures"]:
            if entry["kind"] != "printout":
                continue
            raw = fixture_path(entry).read_bytes()
            with self.subTest(fixture=entry["fixture"]):
                self.assertEqual(len(PDF_PAGE.findall(raw)), entry["pages"])
                self.assertEqual(len(entry["page_size_pt"]), 2)

    def test_the_void_capture_is_labeled_and_fails_per_id(self):
        (void_entry,) = [e for e in manifest()["fixtures"] if e.get("void")]
        self.assertEqual(void_entry["segment"], "p4_byid_fetch_raw")
        body = json.loads((FIXTURE_DIR / void_entry["fixture"]).read_text())["body"]
        member = body[0]["itemIds"][0]
        self.assertEqual(member["status"], "FAIL")
        self.assertEqual(member["errorResponse"]["message"], "id not found")

    def test_the_p6_standalone_fetch_fails_per_id_on_a_real_print_id(self):
        entries = {e["fixture"]: e for e in manifest()["fixtures"]}
        booking = json.loads(
            (FIXTURE_DIR / "p6-cn23-standalone-gateway.response.json").read_text()
        )["body"]
        (assigned,) = booking["bookingResponse"]["idInformation"][0]["ids"]
        self.assertEqual(assigned["idType"], "itemId")
        self.assertRegex(assigned["printId"], r"^[0-9a-f]{32}$")
        (printout,) = booking["labelPrintout"]
        self.assertEqual(printout["printoutComposition"]["cn23"], 1)
        self.assertEqual(printout["printoutComposition"]["label"], 1)
        byid_entry = entries["p6-cn23-standalone-byid-pdf.response.json"]
        self.assertNotIn("void", byid_entry)
        body = json.loads((FIXTURE_DIR / byid_entry["fixture"]).read_text())["body"]
        (entry,) = body
        (member,) = entry["itemIds"]
        self.assertEqual(member["status"], "FAIL")
        self.assertEqual(member["errorResponse"]["message"], "id not found")
        self.assertNotIn("printout", entry)

    def test_the_p7_label_size_bookings_compose_label_and_cn23(self):
        cases = {
            "p7-label-size-small-zpl.response.json": "ZPL",
            "p7-label-size-small-pdf.response.json": "PDF",
            "p7-label-size-ste-pdf.response.json": "PDF",
            "p7-label-size-ste-zpl.response.json": "ZPL",
        }
        entries = {e["fixture"]: e for e in manifest()["fixtures"]}
        for fixture, label_format in cases.items():
            with self.subTest(fixture=fixture):
                self.assertTrue(entries[fixture]["byte_identical"])
                body = json.loads((FIXTURE_DIR / fixture).read_text())["body"]
                (assigned,) = body["bookingResponse"]["idInformation"][0]["ids"]
                self.assertEqual(assigned["idType"], "itemId")
                self.assertRegex(assigned["printId"], r"^[0-9a-f]{32}$")
                (printout,) = body["labelPrintout"]
                composition = {
                    kind: count
                    for kind, count in printout["printoutComposition"].items()
                    if count
                }
                self.assertEqual(composition, {"cn23": 1, "label": 1})
                self.assertEqual(printout["printout"]["labelFormat"], label_format)
                data = printout["printout"]["data"]
                self.assertIn("omitted", data)
                self.assertRegex(data["sha256"][0], r"^[0-9a-f]{64}$")

    def test_the_p8_phone_policy_bookings_are_accepted_labels(self):
        cases = {
            "p8-phone-policy-17-always.response.json": "17",
            "p8-phone-policy-17-omit.response.json": "17",
            "p8-phone-policy-18-omit.response.json": "18",
            "p8-phone-policy-18-no-consignee-phone.response.json": "18",
        }
        entries = {e["fixture"]: e for e in manifest()["fixtures"]}
        for fixture, service in cases.items():
            with self.subTest(fixture=fixture):
                entry = entries[fixture]
                self.assertTrue(entry["byte_identical"])
                self.assertTrue(
                    entry["probe_note"].endswith("phone-number-policy-sandbox-probe.md")
                )
                body = json.loads((FIXTURE_DIR / fixture).read_text())["body"]
                (information,) = body["bookingResponse"]["idInformation"]
                self.assertEqual(information["status"], "OK")
                (assigned,) = information["ids"]
                self.assertEqual(assigned["idType"], "itemId")
                self.assertRegex(assigned["printId"], r"^[0-9a-f]{32}$")
                faults = information["errorResponse"]["compositeFault"]["faults"]
                self.assertEqual(
                    [fault["faultCode"] for fault in faults], ["SAE-BR-25062401"]
                )
                (printout,) = body["labelPrintout"]
                self.assertEqual(printout["itemIds"][0]["basicServiceCode"], service)
                composition = {
                    kind: count
                    for kind, count in printout["printoutComposition"].items()
                    if count
                }
                self.assertEqual(composition, {"label": 1})
                self.assertEqual(printout["printout"]["labelFormat"], "PDF")
                data = printout["printout"]["data"]
                self.assertIn("omitted", data)
                self.assertRegex(data["sha256"][0], r"^[0-9a-f]{64}$")
                self.assertNotIn("SAO-HR-25060301", json.dumps(body))

    def test_the_p9_type_id_lookups_accept_per_country(self):
        # case: (SE, DK, FI, NO outcomes); a list is the accepted point
        # typeIds, a str the single fault's code and explanation text.
        refused = 'invalidTypeId: Invalid typeId: {} for countryCode: {}'
        empty = "API-400: No service points found"
        def fi_no(type_id: int) -> typing.Tuple[str, str]:
            return refused.format(type_id, "FI"), refused.format(type_id, "NO")

        cases: typing.Dict[str, typing.Tuple[typing.Any, ...]] = {
            "4": (refused.format(4, "SE"), empty, *fi_no(4)),
            "6": (refused.format(6, "SE"), [6], *fi_no(6)),
            "24": ([24], refused.format(24, "DK"), *fi_no(24)),
            "25": ([25], refused.format(25, "DK"), *fi_no(25)),
            "37": (refused.format(37, "SE"), refused.format(37, "DK"), fi_no(37)[0], [37]),
            "38": (refused.format(38, "SE"), refused.format(38, "DK"), [38], fi_no(38)[1]),
            "44": (refused.format(44, "SE"), [44], *fi_no(44)),
            "46": (refused.format(46, "SE"), empty, *fi_no(46)),
            "54": ([54], refused.format(54, "DK"), *fi_no(54)),
            "61": (refused.format(61, "SE"), refused.format(61, "DK"), *fi_no(61)),
            "2": ([2], [2], [2], [2]),
            "full": (refused.format(4, "SE"), refused.format(24, "DK"), *fi_no(4)),
            "reduced": ([2, 25], [2, 6, 44], [2, 38], [2, 37]),
        }
        entries = {e["fixture"]: e for e in manifest()["fixtures"]}
        for case, expected in cases.items():
            for prefix, outcome in zip(("", "dk-", "fi-", "no-"), expected, strict=True):
                fixture = f"p9-type-id-{prefix}{case}.response.json"
                with self.subTest(fixture=fixture):
                    entry = entries[fixture]
                    self.assertTrue(entry["byte_identical"])
                    self.assertTrue(
                        entry["probe_note"].endswith("service-point-type-id-sandbox-probe.md")
                    )
                    document = json.loads((FIXTURE_DIR / fixture).read_text())
                    information = document["body"]["servicePointInformationResponse"]
                    if isinstance(outcome, str):
                        self.assertEqual(document["transport"], "error")
                        self.assertNotIn("servicePoints", information)
                        (fault,) = information["compositeFault"]["faults"]
                        self.assertEqual(
                            f"{fault['faultCode']}: {fault['explanationText']}", outcome
                        )
                    else:
                        self.assertEqual(document["transport"], "response")
                        points = information["servicePoints"]
                        self.assertEqual(len(points), 10 if case != "24" else 1)
                        self.assertEqual(
                            sorted({point["type"]["typeId"] for point in points}),
                            outcome,
                        )

    def test_the_p9_code_resolved_booking_is_an_accepted_label(self):
        fixture = "p9-service-point-code.response.json"
        entry = {e["fixture"]: e for e in manifest()["fixtures"]}[fixture]
        self.assertTrue(entry["byte_identical"])
        self.assertTrue(entry["probe_note"].endswith("service-point-type-id-sandbox-probe.md"))
        body = json.loads((FIXTURE_DIR / fixture).read_text())["body"]
        (information,) = body["bookingResponse"]["idInformation"]
        self.assertEqual(information["status"], "OK")
        (assigned,) = information["ids"]
        self.assertEqual(assigned["idType"], "itemId")
        self.assertRegex(assigned["printId"], r"^[0-9a-f]{32}$")
        faults = information["errorResponse"]["compositeFault"]["faults"]
        self.assertEqual([fault["faultCode"] for fault in faults], ["SAE-BR-25062401"])
        (printout,) = body["labelPrintout"]
        self.assertEqual(printout["itemIds"][0]["basicServiceCode"], "19")
        composition = {
            kind: count for kind, count in printout["printoutComposition"].items() if count
        }
        self.assertEqual(composition, {"label": 1})
        self.assertEqual(printout["printout"]["labelFormat"], "PDF")
        data = printout["printout"]["data"]
        self.assertIn("omitted", data)
        self.assertRegex(data["sha256"][0], r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
