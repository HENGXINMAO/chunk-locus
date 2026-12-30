"""Audit an ordered set of literal chunks against one source. Python 3.10+."""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

LIMIT = 250_000
MAX_INPUT = 8_388_608
UNITS = ("codepoint", "utf8", "utf16")


class InputError(ValueError):
    """A malformed input or an exceeded resource budget."""


def require(condition, message):
    if not condition:
        raise InputError(message)


def width(s, unit):
    if unit == "utf8":
        return len(s.encode("utf-8"))
    if unit == "utf16":
        return len(s.encode("utf-16-le")) // 2
    return len(s)


def boundaries(source, unit):
    if unit == "codepoint":
        return range(len(source) + 1)
    coords = [0]
    for char in source:
        coords.append(coords[-1] + width(char, unit))
    return coords


@dataclass
class Layer:
    hits: list[int]
    length: int
    pin: int | None
    problem: str | None


def occurrences(source, text):
    """Find overlapping hits, switching to a linear scan for dense long repeats."""
    pos = 0
    count = 0
    while count < 16 or len(text) <= 64:
        pos = source.find(text, pos)
        if pos < 0:
            return
        yield pos
        pos += 1
        count += 1
    # A repeated long pattern can otherwise rescan most of itself on every hit.
    fail = [0] * len(text)
    matched = 0
    for i in range(1, len(text)):
        while matched and text[matched] != text[i]:
            matched = fail[matched - 1]
        if text[matched] == text[i]:
            matched += 1
        fail[i] = matched
    matched = 0
    for i in range(pos, len(source)):
        while matched and text[matched] != source[i]:
            matched = fail[matched - 1]
        if text[matched] == source[i]:
            matched += 1
        if matched == len(text):
            yield i + 1 - matched
            matched = fail[matched - 1]


def parse(data):
    require(
        type(data) is dict
        and not set(data) - {"source", "chunks", "unit", "max_gap", "max_overlap"},
        "Expected a single source object with known fields.",
    )
    source = data.get("source")
    chunks = data.get("chunks")
    unit = data.get("unit", "codepoint")
    require(
        isinstance(source, str) and 1 <= len(source) <= 500000,
        "Expected 1–500000 source code points.",
    )
    require(
        isinstance(chunks, list) and 1 <= len(chunks) <= 2000, "Expected 1–2000 chunks."
    )
    require(unit in UNITS, "Unit must be codepoint, utf8 or utf16.")
    for key in ("max_gap", "max_overlap"):
        if key in data:
            require(
                type(data[key]) is int and 0 <= data[key] <= 2**53 - 1,
                "Limits must be nonnegative safe integers.",
            )
    source.encode("utf-8")
    coords = boundaries(source, unit)
    total = 0
    layers = []
    cache = {}
    for i, item in enumerate(chunks):
        if isinstance(item, str):
            item = {"text": item}
        require(
            type(item) is dict and not set(item) - {"text", "start"},
            f"Invalid chunk fields at index {i}.",
        )
        text = item.get("text")
        pin = item.get("start")
        require(
            isinstance(text, str) and text, f"Expected a nonempty string at chunk {i}."
        )
        require(
            "start" not in item or type(pin) is int and abs(pin) <= 2**53 - 1,
            f"Invalid start at chunk {i}.",
        )
        text.encode("utf-8")
        if text not in cache:
            hits = []
            for index in occurrences(source, text):
                hits.append(coords[index])
                require(
                    total + len(hits) <= LIMIT,
                    "Too many literal occurrences. Split the input into smaller source documents.",
                )
            cache[text] = hits
        hits = cache[text]
        total += len(hits)
        require(
            total <= LIMIT,
            "Too many literal occurrences. Split the input into smaller source documents.",
        )
        issue = None
        if not hits:
            issue = "absent"
        elif pin is not None:
            j = bisect_left(coords, pin)
            if pin < 0 or pin > coords[-1]:
                issue = "out_of_range"
            elif coords[j] != pin:
                issue = "inside_character"
            elif not source.startswith(text, j):
                issue = "wrong_text"
        layers.append(Layer(hits, width(text, unit), pin, issue))
    return layers, coords[-1], unit


def constraints(layers, size, gap, overlap):
    # For starts x and y, require x<y and x+L<y+M, with optional gap/overlap caps.
    return [
        (max(1, a.length - b.length + 1, a.length - overlap), a.length + gap)
        for a, b in itertools.pairwise(layers)
    ]


def viable(rows, limits):
    """Keep positions reachable from both ends. Return the first empty prefix if any."""
    forward = []
    for i, row in enumerate(rows):
        if not i:
            live = row
        else:
            lo, hi = limits[i - 1]
            left = forward[-1]
            live = [
                y for y in row if bisect_left(left, y - hi) < bisect_right(left, y - lo)
            ]
        if not live:
            return [], i
        forward.append(live)
    for i in range(len(rows) - 2, -1, -1):
        lo, hi = limits[i]
        right = forward[i + 1]
        forward[i] = [
            x
            for x in forward[i]
            if bisect_left(right, x + lo) < bisect_right(right, x + hi)
        ]
    return forward, None


def merged(intervals):
    result = []
    for lo, hi in sorted(intervals):
        if lo >= hi:
            continue
        if result and lo <= result[-1][1]:
            result[-1][1] = max(hi, result[-1][1])
        else:
            result.append([lo, hi])
    return result


def complement(intervals, size):
    start = 0
    out = []
    for lo, hi in intervals:
        if start < lo:
            out.append([start, lo])
        start = hi
    if start < size:
        out.append([start, size])
    return out


def coverage(rows, layers, limits, size):
    """A character can be skipped at the edges or in a gap on a viable edge."""
    covered = merged(
        (x, x + layer.length) for xs, layer in zip(rows, layers) for x in xs
    )
    gaps = [(0, rows[0][-1]), (rows[-1][0] + layers[-1].length, size)]
    for i, (_, hi) in enumerate(limits):
        right = rows[i + 1]
        for x in rows[i]:
            # There is at least one successor. The furthest eligible one contains
            # every shorter skip that starts at this same end coordinate.
            y = right[bisect_right(right, x + hi) - 1]
            end = x + layers[i].length
            if end < y:
                gaps.append((end, y))
    can_skip = merged(gaps)
    always = complement(can_skip, size)
    never = complement(covered, size)
    return {
        "always": always,
        "sometimes": complement(merged(always + never), size),
        "never": never,
    }


def audit(data):
    try:
        layers, size, unit = parse(data)
    except UnicodeError as exc:
        raise InputError("Invalid Unicode scalar value.") from exc
    limits = constraints(
        layers, size, data.get("max_gap", size), data.get("max_overlap", size)
    )
    constrained = [
        [] if r.problem else r.hits if r.pin is None else [r.pin] for r in layers
    ]
    live, failed = viable(constrained, limits)
    report = {
        "unit": unit,
        "length": size,
        "status": "impossible",
        "ok": False,
        "first_infeasible_prefix_end": failed,
        "chunks": [],
        "coverage": None,
    }
    for i, r in enumerate(layers):
        report["chunks"].append(
            {
                "index": i,
                "length": r.length,
                "claimed_start": r.pin,
                "literal_count": len(r.hits),
                "issue": r.problem,
                "starts": live[i] if live else [],
            }
        )
    if not live:
        if not layers[failed].problem:
            report["chunks"][failed]["issue"] = "order_or_spacing"
        if any(row.pin is not None for row in layers):
            loose, _ = viable([r.hits for r in layers], limits)
            if loose:
                report["without_anchors"] = {
                    "forced_starts": [xs[0] if len(xs) == 1 else None for xs in loose]
                }
        return report
    report["status"] = "unique" if all(len(xs) == 1 for xs in live) else "ambiguous"
    report["coverage"] = coverage(live, layers, limits, size)
    report["ok"] = report["status"] == "unique" and not report["coverage"]["never"]
    report["witnesses"] = {
        "earliest": [xs[0] for xs in live],
        "latest": [xs[-1] for xs in live],
    }
    return report


def read_input(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    else:
        with open(path, "rb") as f:
            raw = f.read(MAX_INPUT + 1)
    require(len(raw) <= MAX_INPUT, "Input exceeds 8 MiB.")

    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), "Duplicate JSON key.")
        return value

    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="UTF-8 JSON path or - for stdin")
    parser.add_argument(
        "--html",
        action="store_true",
        help="Print a standalone HTML report instead of JSON",
    )
    args = parser.parse_args(argv)
    try:
        report = audit(read_input(args.file))
        if args.html:
            from locus_report import render

            payload = render(report)
        else:
            payload = json.dumps(report, separators=(",", ":"))
        try:
            sys.stdout.buffer.write(payload.encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
        except OSError:
            # A second flush at interpreter shutdown would override exit code 2.
            sys.stdout.close()
            raise
        return 0 if report["ok"] else 1
    except InputError as exc:
        print(f"chunk-locus: {exc}", file=sys.stderr)
    except (ValueError, RecursionError):
        print("chunk-locus: invalid UTF-8 JSON", file=sys.stderr)
    except OSError:
        print("chunk-locus: cannot read input or write output", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
