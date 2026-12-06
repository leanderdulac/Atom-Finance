"""Fail a Markdown report that cites a metric no producer script printed.

Research and paper only. ``eligible_for_live_trading`` stays false.

Usage::

    python -m scripts.report_guard.check_report [PATH ...] [--strict] [--json]

PATH is a Markdown file or a directory (default ``docs/reports``). A report opts in to checking with a
header comment naming its evidence files (paths relative to the report)::

    <!-- report-guard: sources=pilot/evidence.jsonl,pilot/billing.json -->

``.jsonl`` sources are ledgers (see ``ledger.py``); ``.json`` sources are flattened and every finite
number in them counts as printed. The checker finds, in tables and in prose, every IC, t-stat, hit rate,
CRPS, coverage, Sharpe, DSR, VaR, CVaR and US$ amount, and requires a ledger entry of the same kind
within the rounding tolerance of the digits the report printed (half a unit of the last printed digit).
A gap must be written ``não encontrado``; it is never estimated. The phrase carries no number, so there is
nothing to check, and it never excuses a number printed next to it: a number the ledger lacks is a failure.

A report without the header that cites any checked number fails, unless it is listed in
``legacy_unguarded.txt`` (reports written before the guard existed; they are reported as unchecked).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .ledger import Entry, Ledger

HEADER_RE = re.compile(r"<!--\s*report-guard:\s*sources=([^>]*?)\s*-->")
LEGACY_FILE = Path(__file__).with_name("legacy_unguarded.txt")

NUM = r"[-−–]?(?:\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
KEYWORDS = {
    "IC": "ic", "ICs": "ic", "t-stat": "t", "t": "t", "hit rate": "hit", "Hit rate": "hit", "hit": "hit", "Hit": "hit",
    "taxa de acerto": "hit", "CRPS": "crps", "Sharpe": "sharpe", "SR": "sharpe", "DSR": "dsr", "VaR": "var",
    "CVaR": "cvar",
}
_KW = "|".join(re.escape(k) for k in sorted(KEYWORDS, key=len, reverse=True))
# keyword, a short gap with no digit or sentence break, then a number with decimals or a percent sign
PROSE_RE = re.compile(
    rf"(?<![\w-])(?P<kw>{_KW})(?![\w])"
    rf"(?P<gap>(?:(?!(?<![\w-])(?:{_KW})(?![\w]))[^\d\n|.;:]){{0,24}}?)"
    rf"(?P<num>{NUM})(?P<pct>\s?%)?")
IC_LIST_RE = re.compile(rf"\bICs\b[^\n]*?:\s*(?P<list>(?:{NUM}\s*;?\s*)+)")
USD_RE = re.compile(rf"US\$\s*(?P<num>{NUM})")
USD_RANGE_RE = re.compile(rf"US\$\s*{NUM}\s*[–-]\s*(?P<num>{NUM})")
NUM_RE = re.compile(NUM)


@dataclass
class Finding:
    file: str
    line: int
    kind: str
    printed: str
    status: str  # ok | missing
    evidence: str = ""

    def as_json(self) -> dict:
        return self.__dict__


def candidates(token: str, pct: bool) -> list[tuple[float, int, bool]]:
    """Readings of a printed token as (value, decimals, is_percent). Both thousands and decimal dots are tried."""
    t = token.replace("−", "-").replace("–", "-")
    out: list[tuple[float, int, bool]] = []
    if "," in t:
        body = t.replace(".", "")
        d = len(body.split(",")[1])
        out.append((float(body.replace(",", ".")), d, pct))
    elif "." in t:
        left, right = t.split(".", 1) if t.count(".") == 1 else (None, None)
        out.append((float(t), len(right), pct) if left is not None else (float(t.replace(".", "")), 0, pct))
        if left is not None and len(right) == 3 and left.lstrip("-") not in ("0", "") and len(left.lstrip("-")) <= 3:
            out.append((float(left + right), 0, pct))
        if left is None:
            pass
    else:
        out.append((float(t), 0, pct))
    return out


def has_fraction(token: str) -> bool:
    return bool(re.search(r"[.,]\d", token))


def matches(entry: Entry, cand: tuple[float, int, bool]) -> bool:
    v, d, pct = cand
    tol = 0.5 * 10 ** (-d) + 1e-12
    if abs(v - entry.value) <= tol:
        return True
    return pct and abs(v / 100.0 - entry.value) <= tol / 100.0


def check_number(ledger: Ledger, kind: str, token: str, pct: bool) -> tuple[bool, str]:
    cands = candidates(token, pct)
    for e in ledger.entries:
        if e.kind != kind:
            continue
        if any(matches(e, c) for c in cands):
            where = f"{e.source}:{e.line}" if e.line else e.source
            return True, f"{e.key} = {e.value:.6g} ({where})"
    return False, ""


def header_kind(header: str) -> str | None:
    h = re.sub(r"[*`]", "", header).strip().lower()
    if "us$" in h or h.startswith(("custo", "cost")):
        return "usd"
    if h == "ic" or h.startswith("ic "):
        return "ic"
    if h in ("t", "t-stat", "t stat"):
        return "t"
    if h.startswith(("hit", "taxa de acerto")):
        return "hit"
    if h.startswith(("crps", "skill")):
        return "crps"
    if h.startswith("cov"):
        return "coverage"
    if h.startswith(("sr", "sharpe")):
        return "sharpe"
    if h == "dsr" or h.startswith("dsr "):
        return "dsr"
    if h.startswith("cvar"):
        return "cvar"
    if h.startswith("var"):
        return "var"
    return None


def split_row(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def is_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", line.strip()))


def clean_cell(cell: str) -> str:
    return re.sub(r"[*`]", "", cell).strip()


def scan_text(text: str):
    """Yield (kind, token, pct, label) for every checked number in free text."""
    spans: list[tuple[int, int]] = []
    for m in IC_LIST_RE.finditer(text):
        for n in NUM_RE.finditer(m.group("list")):
            if has_fraction(n.group(0)):
                yield "ic", n.group(0), False, "ic"
        spans.append(m.span())
    for m in PROSE_RE.finditer(text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        tok = m.group("num")
        if has_fraction(tok) or m.group("pct"):
            yield KEYWORDS[m.group("kw")], tok, bool(m.group("pct")), m.group("kw")
    for m in USD_RE.finditer(text):
        yield "usd", m.group("num"), False, "US$"
    for m in USD_RANGE_RE.finditer(text):
        yield "usd", m.group("num"), False, "US$"


def iter_checked(text: str):
    """Yield (line_number, kind, token, pct) for every number a report cites."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            kinds = [header_kind(h) for h in split_row(line)]
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                for col, cell in enumerate(split_row(lines[j])):
                    kind = kinds[col] if col < len(kinds) else None
                    c = clean_cell(cell)
                    if c.lower() in ("n/a", "", "—", "-", "–"):
                        continue
                    if kind and re.fullmatch(rf"{NUM}\s?%?", c):
                        yield j + 1, kind, re.sub(r"\s?%", "", c), c.endswith("%")
                    else:
                        for k, tok, pct, _ in scan_text(c):
                            yield j + 1, k, tok, pct
                j += 1
            i = j
            continue
        if not HEADER_RE.search(line):
            for k, tok, pct, _ in scan_text(line):
                yield i + 1, k, tok, pct
        i += 1


def load_ledger(report: Path, sources: list[str]) -> Ledger:
    led = Ledger()
    for s in sources:
        p = (report.parent / s).resolve()
        if not p.exists():
            raise FileNotFoundError(f"{report}: source {s} not found")
        led.extend(Ledger.read(p).entries)
    return led


def declared_sources(text: str) -> list[str] | None:
    m = HEADER_RE.search(text)
    if not m:
        return None
    return [s.strip() for s in m.group(1).split(",") if s.strip()]


def check_text(text: str, ledger: Ledger, name: str = "report.md") -> list[Finding]:
    """Pure check: every cited number against ``ledger``. Used by the CLI and by tests."""
    res = []
    for line, kind, tok, pct in iter_checked(text):
        ok, ev = check_number(ledger, kind, tok, pct)
        res.append(Finding(name, line, kind, tok + ("%" if pct else ""), "ok" if ok else "missing", ev))
    return res


def legacy_set(root: Path) -> set[str]:
    if not LEGACY_FILE.exists():
        return set()
    return {ln.strip() for ln in LEGACY_FILE.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")}


def collect(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        out += sorted(p.rglob("*.md")) if p.is_dir() else [p]
    return out


def check_file(path: Path, root: Path, strict: bool = False) -> tuple[str, list[Finding]]:
    """Return (status, findings). Status: ok | fail | unguarded-legacy | unguarded-fail | no-numbers."""
    text = path.read_text(encoding="utf-8")
    rel = str(path.resolve().relative_to(root.resolve())) if path.resolve().is_relative_to(root.resolve()) else str(path)
    sources = declared_sources(text)
    if sources is None:
        cited = [Finding(rel, ln, k, t, "missing", "no report-guard header") for ln, k, t, _ in iter_checked(text)]
        if not cited:
            return "no-numbers", []
        return ("unguarded-legacy" if (rel in legacy_set(root) and not strict) else "unguarded-fail"), cited
    findings = check_text(text, load_ledger(path, sources), rel)
    return ("fail" if any(f.status == "missing" for f in findings) else "ok"), findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", default=["docs/reports"])
    ap.add_argument("--root", default=".", help="repository root, used for relative names")
    ap.add_argument("--strict", action="store_true", help="legacy reports without a header also fail")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root)
    failures = 0
    summary = []
    for f in collect([Path(p) for p in a.paths]):
        status, findings = check_file(f, root, a.strict)
        bad = [x for x in findings if x.status == "missing"]
        if status in ("fail", "unguarded-fail"):
            failures += 1
        summary.append({"file": str(f), "status": status, "checked": len(findings), "missing": len(bad)})
        if not a.json:
            if status in ("fail", "unguarded-fail"):
                print(f"FAIL {f}: {len(bad)} number(s) not in the ledger" if status == "fail"
                      else f"FAIL {f}: cites {len(bad)} checked number(s) and has no report-guard header")
                for x in bad[:50]:
                    print(f"  line {x.line}: {x.kind} {x.printed}")
            elif status == "unguarded-legacy":
                print(f"UNCHECKED (legacy) {f}: {len(findings)} number(s), no ledger")
            elif status == "ok":
                print(f"ok {f}: {len(findings)} number(s) match the ledger")
    if a.json:
        print(json.dumps(summary, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
