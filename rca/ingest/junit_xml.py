"""JUnit XML — the lingua franca of CI.

Jenkins, GitLab CI, Azure DevOps and Playwright's junit reporter all emit it, so
supporting it means the system plugs into an existing pipeline with no changes
on the CI side.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

from ..core.errors import IngestError
from ..core.models import FailureRecord
from .base import FailureLoader, LoadedFailures, make_record_id, parse_float, parse_timestamp
from .playwright_json import extract_correlation_ids, strip_ansi


class JUnitXMLLoader(FailureLoader):
    name = "junit-xml"
    extensions = (".xml",)

    def can_load(self, path: Path) -> bool:
        if path.suffix.lower() != ".xml":
            return False
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            return False
        return "<testsuite" in head

    def load(self, path: Path) -> LoadedFailures:
        try:
            root = ElementTree.parse(path).getroot()
        except ElementTree.ParseError as exc:
            raise IngestError(f"{path.name} is not valid XML: {exc}") from exc

        result = LoadedFailures(source_path=path, format_name=self.name)
        suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")

        for suite in suites:
            suite_name = suite.get("name", "")
            suite_time = parse_timestamp(suite.get("timestamp"))
            for case in suite.findall("testcase"):
                problem = case.find("failure")
                if problem is None:
                    problem = case.find("error")
                if problem is None:
                    continue

                message = strip_ansi(problem.get("message") or "")
                body = strip_ansi((problem.text or "").strip())
                if not message and not body:
                    message = "Test failed with no message recorded"

                title = case.get("name", "")
                spec_file = case.get("file") or case.get("classname") or ""
                haystack = f"{message}\n{body}"

                result.records.append(
                    FailureRecord(
                        id=make_record_id(spec_file, title, message[:200]),
                        test_title=title,
                        suite=suite_name,
                        spec_file=spec_file,
                        error_message=message or body[:500],
                        error_type=problem.get("type") or "",
                        stack_trace=body,
                        started_at=parse_timestamp(case.get("timestamp")) or suite_time,
                        duration_ms=(parse_float(case.get("time")) or 0.0) * 1000 or None,
                        status="failed",
                        correlation_ids=extract_correlation_ids(haystack),
                        raw={"classname": case.get("classname", "")},
                    )
                )

        if not result.records:
            raise IngestError(f"{path.name} contains no <failure> or <error> elements.")
        return result
