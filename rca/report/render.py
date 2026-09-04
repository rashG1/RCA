"""Renders a run into Markdown, HTML and JSON.

Three formats because three audiences read this: an engineer skims the Markdown
in a pull request, a QA lead opens the HTML and drills into evidence, and a
dashboard consumes the JSON. They are generated from the same data so they can
never disagree.

Templates live in ``rca/report/templates`` and can be overridden per project by
dropping a file of the same name into ``config/templates/`` — a client can put
their own branding and their own section order on the output without forking
anything.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, select_autoescape

from ..core.config import Config
from ..core.models import RunResult

#: Confidence band → (label, css class). Bands, not numbers: a reader can act on
#: "likely" but not on the difference between 0.62 and 0.67.
BAND_STYLES = {
    "confirmed": ("Confirmed", "band-confirmed"),
    "likely": ("Likely", "band-likely"),
    "possible": ("Possible", "band-possible"),
    "speculative": ("Speculative", "band-speculative"),
    "unknown": ("Undetermined", "band-unknown"),
}

DOMAIN_LABELS = {
    "product_defect": "Product defect",
    "test_defect": "Test defect",
    "test_data": "Test data",
    "environment": "Environment",
    "infrastructure": "Infrastructure",
    "flake": "Flake",
    "undetermined": "Undetermined",
}


class ReportRenderer:
    def __init__(self, config: Config) -> None:
        self.config = config
        search_paths = [str(Path(__file__).parent / "templates")]
        override = config.resolve("config/templates")
        if override.exists():
            search_paths.insert(0, str(override))

        self.env = Environment(
            loader=ChoiceLoader([FileSystemLoader(path) for path in search_paths]),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.filters["band"] = lambda label: BAND_STYLES.get(label, BAND_STYLES["unknown"])[0]
        self.env.filters["band_class"] = lambda label: BAND_STYLES.get(label, BAND_STYLES["unknown"])[1]
        self.env.filters["domain"] = lambda value: DOMAIN_LABELS.get(str(value), str(value))
        self.env.filters["pct"] = lambda value: f"{float(value or 0) * 100:.0f}%"

    # ------------------------------------------------------------------ #

    def context(self, result: RunResult) -> dict:
        clusters = {c.fingerprint: c for c in result.clusters}
        plans = {p.cluster_fingerprint: p for p in result.plans}

        rows = []
        for verdict in result.verdicts:
            cluster = clusters.get(verdict.cluster_fingerprint)
            bundle = result.bundles.get(verdict.cluster_fingerprint)
            rows.append(
                {
                    "verdict": verdict,
                    "cluster": cluster,
                    "plan": plans.get(verdict.cluster_fingerprint),
                    "bundle": bundle,
                    "evidence": {e.id: e for e in (bundle.items if bundle else [])},
                    "cited": [
                        e
                        for e in (bundle.items if bundle else [])
                        if e.id in set(verdict.evidence_used)
                    ],
                }
            )

        # Impact ordering: the thing breaking the most tests goes first, since
        # that is the one a reader wants to act on.
        rows.sort(key=lambda row: -(row["cluster"].count if row["cluster"] else 0))

        by_domain: dict[str, int] = {}
        for row in rows:
            key = row["verdict"].fault_domain.value
            by_domain[key] = by_domain.get(key, 0) + (row["cluster"].count if row["cluster"] else 1)

        uninvestigated = [
            c for c in result.clusters if c.fingerprint not in {v.cluster_fingerprint for v in result.verdicts}
        ]

        return {
            "result": result,
            "rows": rows,
            "stats": result.stats,
            "project": self.config.project,
            "by_domain": by_domain,
            "domain_labels": DOMAIN_LABELS,
            "uninvestigated": uninvestigated,
            "generated_at": datetime.now(timezone.utc),
            "include_evidence": self.config.report.include_evidence,
            "total_failures": sum(c.count for c in result.clusters),
        }

    def render(self, result: RunResult, fmt: str) -> str:
        if fmt == "json":
            return json.dumps(
                result.model_dump(mode="json"), indent=2, ensure_ascii=False, default=str
            )
        template = self.env.get_template(f"report.{'html' if fmt == 'html' else 'md'}.j2")
        return template.render(**self.context(result))

    def write(self, result: RunResult, formats: list[str] | None = None) -> list[Path]:
        formats = formats or self.config.report.formats
        out_dir = self.config.resolve(self.config.report.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        written: list[Path] = []
        extensions = {"markdown": "md", "md": "md", "html": "html", "json": "json"}
        for fmt in formats:
            key = "markdown" if fmt in {"md", "markdown"} else fmt
            if key not in {"markdown", "html", "json"}:
                continue
            path = out_dir / f"{result.run_id}.{extensions[fmt]}"
            path.write_text(self.render(result, key), encoding="utf-8")
            written.append(path)
        return written
