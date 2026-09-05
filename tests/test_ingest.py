"""Ingestion: format detection, column aliasing, and normalisation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rca.core.errors import IngestError
from rca.ingest import detect_loader, load_failures
from rca.ingest.base import build_field_map, parse_timestamp

ROOT = Path(__file__).resolve().parents[1]


class TestFieldMapping:
    def test_matches_headers_regardless_of_spelling(self):
        mapping = build_field_map(["Test Case", "Error Message", "Spec File", "Status Code"])
        assert mapping["test_title"] == "Test Case"
        assert mapping["error_message"] == "Error Message"
        assert mapping["spec_file"] == "Spec File"
        assert mapping["api_status"] == "Status Code"

    def test_matches_snake_and_camel_case(self):
        mapping = build_field_map(["failure_reason", "specFile"])
        assert mapping["error_message"] == "failure_reason"
        assert mapping["spec_file"] == "specFile"

    def test_extra_aliases_extend_the_table(self):
        # A client keeps their own vocabulary instead of renaming a spreadsheet.
        mapping = build_field_map(
            ["Observed Outcome"], {"error_message": ["Observed Outcome"]}
        )
        assert mapping["error_message"] == "Observed Outcome"

    @pytest.mark.parametrize(
        "header,field",
        [
            ("Defect Description", "error_message"),
            ("Bug Description", "error_message"),
            ("Observed Behaviour", "error_message"),
            ("Actual Result", "error_message"),
            ("Script Path", "spec_file"),
            ("Scenario Name", "test_title"),
            ("Execution Status", "status"),
            ("Trace Ref", "correlation_ids"),
            ("HTTP Code", "api_status"),
        ],
    )
    def test_recognises_common_qa_spreadsheet_headings(self, header, field):
        # Every heading covered here is one a client does not have to configure.
        assert build_field_map([header])[field] == header

    def test_precise_headings_win_over_vague_ones(self):
        # A sheet with both must not bind the error to the notes column.
        mapping = build_field_map(["Comments", "Error Message"])
        assert mapping["error_message"] == "Error Message"


class TestTimestamps:
    @pytest.mark.parametrize(
        "value",
        ["2026-09-02T14:02:11Z", "2026-09-02 14:02:11", "2026-09-02", "02/09/2026 14:02:11"],
    )
    def test_parses_common_formats(self, value):
        assert parse_timestamp(value) is not None

    def test_unparseable_returns_none_rather_than_raising(self):
        assert parse_timestamp("last Tuesday") is None
        assert parse_timestamp("") is None


class TestSheetLoader:
    def test_loads_the_sample_sheet(self):
        loaded = load_failures(ROOT / "samples" / "error_sheet.csv")
        assert loaded.format_name == "sheet"
        assert len(loaded.records) == 11

    def test_passing_rows_are_excluded(self):
        loaded = load_failures(ROOT / "samples" / "error_sheet.csv")
        titles = {r.test_title for r in loaded.records}
        assert "deal capture records instrument" not in titles

    def test_correlation_ids_and_api_calls_are_extracted(self):
        loaded = load_failures(ROOT / "samples" / "error_sheet.csv")
        record = next(r for r in loaded.records if "e2e-33fa17b9c008" in r.error_message)
        assert record.correlation_ids == ["e2e-33fa17b9c008"]
        # The route came from a separate column, not the message text.
        assert record.api_calls[0].path == "/api/v1/deals/DL-51ac83/split"
        assert record.api_calls[0].status == 500
        assert record.api_calls[0].method == "POST"

    def test_missing_error_column_is_a_clear_error(self, tmp_path):
        path = tmp_path / "bad.csv"
        path.write_text("Alpha,Beta\n1,2\n", encoding="utf-8")
        with pytest.raises(IngestError) as caught:
            load_failures(path)
        assert "error message" in str(caught.value).lower()


class TestPlaywrightLoader:
    def _report(self, tmp_path: Path) -> Path:
        report = {
            "config": {"rootDir": "/repo"},
            "suites": [
                {
                    "title": "Deal splitting",
                    "file": "trading/deal-split.spec.js",
                    "specs": [
                        {
                            "title": "split settles",
                            "ok": False,
                            "file": "trading/deal-split.spec.js",
                            "tests": [
                                {
                                    "projectName": "chromium",
                                    "results": [
                                        {"status": "failed", "retry": 0, "error": {"message": "first attempt"}},
                                        {
                                            "status": "failed",
                                            "retry": 1,
                                            "duration": 20431,
                                            "startTime": "2026-09-02T14:02:11.000Z",
                                            "error": {
                                                "message": "Timed out; x-correlation-id: e2e-91ab3f18c2d4",
                                                "stack": "at waitForState (fixtures.js:88:11)",
                                            },
                                            "steps": [
                                                {"title": "waitForState", "error": {"message": "boom"}}
                                            ],
                                        },
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        path = tmp_path / "results.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return path

    def test_detected_by_content(self, tmp_path):
        assert detect_loader(self._report(tmp_path)).name == "playwright-json"

    def test_keeps_only_the_final_attempt(self, tmp_path):
        loaded = load_failures(self._report(tmp_path))
        assert len(loaded.records) == 1
        assert loaded.records[0].retry_count == 1
        assert "first attempt" not in loaded.records[0].error_message

    def test_reads_the_http_method_from_the_error_text(self, tmp_path):
        # The method is half the key used to match an OpenAPI operation, so
        # defaulting a POST to GET resolves the wrong contract.
        report = {
            "suites": [
                {
                    "title": "Checkout",
                    "specs": [
                        {
                            "title": "rejects zero quantity",
                            "ok": False,
                            "file": "e2e/checkout.spec.js",
                            "tests": [
                                {
                                    "results": [
                                        {
                                            "status": "failed",
                                            "error": {
                                                "message": "POST https://shop.example/api/cart/checkout "
                                                "responded with status 500"
                                            },
                                        }
                                    ]
                                }
                            ],
                        }
                    ],
                }
            ]
        }
        path = tmp_path / "results.json"
        path.write_text(json.dumps(report), encoding="utf-8")

        call = load_failures(path).records[0].api_calls[0]
        assert call.method == "POST"
        assert call.path == "/api/cart/checkout"
        assert call.status == 500

    def test_extracts_step_and_correlation_id(self, tmp_path):
        record = load_failures(self._report(tmp_path)).records[0]
        assert record.failing_step == "waitForState"
        assert "e2e-91ab3f18c2d4" in record.correlation_ids


class TestJUnitLoader:
    def test_reads_failures(self, tmp_path):
        path = tmp_path / "junit.xml"
        path.write_text(
            '<?xml version="1.0"?>'
            '<testsuites><testsuite name="Sessions" timestamp="2026-09-02T14:38:40">'
            '<testcase name="passes" time="0.4"/>'
            '<testcase name="expires" time="0.9" file="auth/session.spec.js">'
            '<failure message="401 session_expired">stack here</failure>'
            "</testcase></testsuite></testsuites>",
            encoding="utf-8",
        )
        loaded = load_failures(path)
        assert loaded.format_name == "junit-xml"
        assert len(loaded.records) == 1
        assert loaded.records[0].test_title == "expires"
