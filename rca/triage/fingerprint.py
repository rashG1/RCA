"""Error fingerprinting and clustering.

The single highest-leverage step in the pipeline. A regression run that reports
240 red tests is almost never 240 problems — it is usually five or six, each
knocking out a swathe of tests. Fingerprinting collapses the noise so the
expensive analysis runs once per *distinct* problem.

The technique is normalise-then-hash: strip everything variable from the error
text (ids, timestamps, numbers, paths, quoted values) and hash what is left, so
that

    Expected 200 but got 503 for /deals/8f2a/split   (at 14:02:11)
    Expected 200 but got 503 for /deals/77bd/split   (at 14:02:19)

collapse to one fingerprint, while a 404 on the same route stays separate.
"""

from __future__ import annotations

import hashlib
import re

from ..core.models import FailureCluster, FailureRecord

#: Applied in order. Each entry replaces variable content with a stable token.
NORMALISERS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<UUID>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), "<TS>"),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<TIME>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<HEX>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<HASH>"),
    (re.compile(r"https?://[^\s\"'<>)\]]+"), "<URL>"),
    (re.compile(r"(?:[A-Za-z]:)?[\\/][\w.\-\\/]+\.(?:js|ts|tsx|jsx|py|java|go|rb|cs)\b"), "<PATH>"),
    (re.compile(r"\bline \d+\b", re.I), "line <N>"),
    (re.compile(r":\d+:\d+\b"), ":<L>:<C>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?ms\b"), "<MS>ms"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?s(?:ec(?:onds?)?)?\b"), "<S>s"),
    # Quoted literals are usually data, not structure — but keep short ones,
    # since `expected "MAINTENANCE"` is genuinely part of the failure's identity.
    (re.compile(r"([\"'`])([^\"'`\n]{16,})\1"), r"\1<VAL>\1"),
    # A comma-separated run of enum-like tokens is observed data, not structure.
    # `legs=SETTLED,PENDING_SETTLEMENT` and `legs=SETTLED,CONFIRMED` are the same
    # failure seen a moment apart; a single `parent=SPLIT` is left alone because
    # one state name genuinely identifies the failure.
    (re.compile(r"\b[A-Z][A-Z0-9_]{2,}(?:\s*,\s*[A-Z][A-Z0-9_]{2,})+"), "<STATES>"),
    # Any token mixing letters and digits is an identifier: DL-8f2a41,
    # e2e-91ab3f18c2d4, GB00B03MLX29. This is what collapses "the same failure
    # on a different record" into one fingerprint.
    (re.compile(r"\b(?=[\w-]*[A-Za-z])(?=[\w-]*\d)[A-Za-z][\w-]{5,}\b"), "<ID>"),
    (re.compile(r"\b\d{4,}\b"), "<NUM>"),
    (re.compile(r"\s+"), " "),
]

#: Retried in the same run, these produce different-but-equivalent text.
_ATTEMPT_NOISE = re.compile(r"(?i)\b(?:retry|attempt|try)\s*#?\d+\b")


def normalise_message(text: str) -> str:
    """Reduce an error message to its invariant shape."""
    if not text:
        return ""
    out = _ATTEMPT_NOISE.sub("", text)
    for pattern, replacement in NORMALISERS:
        out = pattern.sub(replacement, out)
    return out.strip()[:600]


def _top_frame(stack: str) -> str:
    """First stack frame that belongs to the project, not to node_modules.

    Two different bugs can produce identical assertion text; the frame that
    raised them almost never matches, so including it splits them correctly.
    """
    for line in (stack or "").splitlines():
        line = line.strip()
        if not line.startswith("at "):
            continue
        if "node_modules" in line or "internal/" in line:
            continue
        return normalise_message(line)
    return ""


def fingerprint(record: FailureRecord) -> tuple[str, str]:
    """Return ``(fingerprint_hash, human_readable_signature)``."""
    parts = [
        record.error_type.strip(),
        normalise_message(record.error_message),
        _top_frame(record.stack_trace),
    ]
    # An HTTP status is a strong discriminator: a 401 and a 503 on the same call
    # are unrelated problems even when the assertion text is identical.
    statuses = sorted({str(c.status) for c in record.api_calls if c.status})
    if statuses:
        parts.append("http:" + ",".join(statuses))

    signature = " | ".join(p for p in parts if p)
    digest = hashlib.sha1(signature.encode("utf-8", "ignore")).hexdigest()[:12]
    return digest, signature


def cluster_failures(records: list[FailureRecord]) -> list[FailureCluster]:
    """Group records by fingerprint, largest cluster first.

    Ordering by size is a product decision, not an implementation detail: the
    thing breaking the most tests is what a reader wants at the top of the
    report.
    """
    clusters: dict[str, FailureCluster] = {}
    for record in records:
        digest, signature = fingerprint(record)
        cluster = clusters.get(digest)
        if cluster is None:
            clusters[digest] = FailureCluster(
                fingerprint=digest, signature=signature, records=[record]
            )
        else:
            cluster.records.append(record)

    return sorted(clusters.values(), key=lambda c: (-c.count, c.signature))
