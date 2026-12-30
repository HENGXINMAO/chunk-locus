"""No optional dependencies. Run python -m unittest -v."""

import itertools
import json
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path

from chunk_locus import InputError, audit
from locus_report import render

HERE = Path(__file__).parent


def exhaustive(data):
    """Tiny reference implementation that tries every Cartesian-product path."""
    src = data["source"]
    unit = data.get("unit", "codepoint")

    def distance(s):
        if unit == "utf16":
            return len(s.encode("utf-16-le")) // 2
        if unit == "utf8":
            return len(s.encode())
        return len(s)

    options = []
    for raw in data["chunks"]:
        d = {"text": raw} if isinstance(raw, str) else raw
        options.append(
            [
                (distance(src[:i]), distance(src[: i + len(d["text"])]))
                for i in range(len(src))
                if src.startswith(d["text"], i)
                and ("start" not in d or distance(src[:i]) == d["start"])
            ]
        )
    witnesses = []
    covered = []
    for path in itertools.product(*options):
        if all(
            a < c
            and b < d
            and c - b <= data.get("max_gap", 999)
            and b - c <= data.get("max_overlap", 999)
            for (a, b), (c, d) in itertools.pairwise(path)
        ):
            witnesses.append([a for a, b in path])
            covered.append({p for a, b in path for p in range(a, b)})
    if not witnesses:
        return [], None
    expect = {}
    for p in range(distance(src)):
        count = sum(p in mask for mask in covered)
        expect[p] = (
            "never"
            if not count
            else "always"
            if count == len(witnesses)
            else "sometimes"
        )
    return witnesses, expect


class PlacementTests(unittest.TestCase):
    def test_demo(self):
        data = json.loads((HERE / "demo.json").read_text(encoding="utf-8"))
        r = audit(data)
        self.assertEqual(r["status"], "ambiguous")
        self.assertEqual(r["coverage"]["never"], [[11, 12]])
        self.assertEqual(r["coverage"]["always"], [[0, 2], [4, 5], [7, 8], [12, 16]])
        self.assertEqual(r["chunks"][1]["starts"], [1, 4])
        self.assertEqual(r["chunks"][2]["starts"], [4, 7])
        # A third valid placement omits the center even though both extremes cover it.
        self.assertIn([5, 7], r["coverage"]["sometimes"])

    def test_repeated_windows(self):
        r = audit({"source": "aaaaaa", "chunks": ["aaa"] * 4})
        self.assertTrue(r["ok"])
        self.assertEqual(r["witnesses"]["earliest"], [0, 1, 2, 3])
        self.assertEqual(r["coverage"]["always"], [[0, 6]])

    def test_no_solution_vs_hole(self):
        r = audit({"source": "AA!BB", "chunks": ["AA", "BB"]})
        self.assertEqual(r["status"], "unique")
        self.assertFalse(r["ok"])
        self.assertEqual(r["coverage"]["never"], [[2, 3]])
        for pieces, reason in [
            (["BB", "AA"], "order_or_spacing"),
            (["AA", "!CC"], "absent"),
            (["AA!BB", "BB"], "order_or_spacing"),
            (["AA", "BB"], "order_or_spacing"),
        ]:
            r = audit({"source": "AA!BB", "chunks": pieces, "max_gap": 0})
            self.assertEqual(r["status"], "impossible")
            self.assertIsNone(r["coverage"])
            self.assertEqual(r["chunks"][1]["issue"], reason)
            self.assertEqual(r["first_infeasible_prefix_end"], 1)

    def test_utf_offsets(self):
        for unit, start, length in [
            ("utf8", 4, 7),
            ("utf16", 2, 3),
            ("codepoint", 1, 2),
        ]:
            d = {
                "source": "🎧海",
                "chunks": ["🎧", {"text": "海", "start": start}],
                "unit": unit,
            }
            report = audit(d)
            self.assertTrue(report["ok"])
            self.assertEqual(report["length"], length)
            if start > 1:
                d["chunks"][1]["start"] = 1
                r = audit(d)
                self.assertEqual(r["chunks"][1]["issue"], "inside_character")
                self.assertEqual(r["without_anchors"]["forced_starts"], [0, start])

    def test_claims_and_suggestions(self):
        d = {"source": "ABA", "chunks": [{"text": "A", "start": -1}]}
        r = audit(d)
        self.assertEqual(r["chunks"][0]["issue"], "out_of_range")
        self.assertEqual(r["without_anchors"]["forced_starts"], [None])
        d["chunks"][0]["start"] = 1
        self.assertEqual(audit(d)["chunks"][0]["issue"], "wrong_text")
        d["chunks"][0]["start"] = 2
        self.assertEqual(audit(d)["chunks"][0]["starts"], [2])
        d["chunks"].append("B")
        self.assertEqual(audit(d)["without_anchors"]["forced_starts"], [0, 1])

    def test_limits_are_in_selected_units(self):
        d = {
            "source": "A海Z",
            "chunks": ["A海", "海Z"],
            "unit": "utf8",
            "max_overlap": 2,
        }
        self.assertEqual(audit(d)["status"], "impossible")
        d["max_overlap"] = 3
        self.assertTrue(audit(d)["ok"])
        d.update(chunks=["A", "Z"], max_gap=2)
        self.assertEqual(audit(d)["status"], "impossible")

    def test_no_content_in_reports(self):
        x = "<script>alert(1337)</script>"
        r = audit({"source": x, "chunks": [x]})
        self.assertNotIn("alert", json.dumps(r))
        html = render(r)
        self.assertNotIn("alert", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("https://", html)
        self.assertIn("Every chunk has one place", html)

    def test_invalid(self):
        for change in (
            {"source": ""},
            {"source": "\udfff"},
            {"unit": "tokens"},
            {"max_gap": True},
            {"chunk": ["A"]},
            {"chunks": []},
            {"chunks": [{"text": "A", "start": False}]},
            {"chunks": [""]},
            {"chunks": [{"text": "A", "end": 2}]},
            {"max_overlap": -1},
            {"chunks": ["A"] * 2001},
            {"source": "A" * 501, "chunks": ["A"] * 500},
        ):
            with self.assertRaises(InputError):
                audit({"source": "A", "chunks": ["A"], **change})

    def test_long_overlapping_matches(self):
        src = "ab" * 100 + "a" + "x" + "ab" * 60
        pat = "ab" * 35
        row = audit({"source": src, "chunks": [pat]})["chunks"][0]
        self.assertEqual(
            row["starts"], [i for i in range(len(src)) if src.startswith(pat, i)]
        )

    def test_large_path_count(self):
        # C(500,100) valid paths. No enumerating them.
        r = audit({"source": "X" * 500, "chunks": ["X"] * 100})
        self.assertEqual(r["coverage"]["sometimes"], [[0, 500]])
        self.assertEqual(r["witnesses"]["latest"], list(range(400, 500)))

    def test_compare_to_enumeration(self):
        rng = random.Random(144)
        cases = set()
        for _ in range(3500):
            src = "".join(rng.choices("aab🙂", k=rng.randint(2, 9)))
            chunks = []
            for j in range(rng.randint(1, 4)):
                x = rng.randrange(len(src))
                part = src[x : x + rng.randint(1, 3)]
                chunks.append(
                    part
                    if rng.random() < 0.88
                    else {"text": part, "start": rng.randrange(len(src))}
                )
            d = {
                "source": src,
                "unit": rng.choice(["utf8", "utf16", "codepoint"]),
                "chunks": chunks,
            }
            if rng.random() < 0.45:
                d["max_overlap"] = rng.randrange(5)
            if rng.random() < 0.45:
                d["max_gap"] = rng.randrange(5)
            r = audit(d)
            cases.add(r["status"])
            paths, cov = exhaustive(d)
            if not paths:
                self.assertEqual(r["status"], "impossible", d)
                continue
            self.assertEqual(
                r["status"], "unique" if len(paths) == 1 else "ambiguous", d
            )
            self.assertEqual(r["witnesses"]["earliest"], min(paths), d)
            self.assertEqual(r["witnesses"]["latest"], max(paths), d)
            for i, chunk in enumerate(r["chunks"]):
                self.assertEqual(chunk["starts"], sorted({p[i] for p in paths}), d)
            actual = {}
            for key, intervals in r["coverage"].items():
                for a, b in intervals:
                    for x in range(a, b):
                        self.assertNotIn(x, actual, d)
                        actual[x] = key
            self.assertEqual(actual, cov, d)
            self.assertEqual(
                r["ok"], len(paths) == 1 and "never" not in cov.values(), d
            )
        self.assertEqual(cases, {"unique", "impossible", "ambiguous"})

    def test_closed_output_pipe(self):
        for args in ([], ["--html"]):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)  # No timing dependency on a downstream process.
                with os.fdopen(writer, "wb") as sink:
                    result = subprocess.run(
                        [sys.executable, "-B", str(HERE / "chunk_locus.py"), "-", *args],
                        input=b'{"source":"hi","chunks":["hi"]}',
                        stdout=sink,
                        stderr=subprocess.PIPE,
                        timeout=10,
                    )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"cannot read input or write output", result.stderr)
                self.assertNotIn(b"Exception ignored", result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_cli(self):
        def run(payload, *args):
            return subprocess.run(
                [sys.executable, "-B", str(HERE / "chunk_locus.py"), "-", *args],
                check=False,
                input=payload,
                capture_output=True,
            )

        good = b'{"source":"hello","chunks":["hel","llo"]}'
        r = run(good)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["ok"])
        r = run(good.replace(b'"hel"', b'"missing"'), "--html")
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"No consistent", r.stdout)
        for payload in (
            b"not JSON",
            b"\xff",
            b'{"source":"x","source":"a","chunks":["a"]}',
        ):
            r = run(payload)
            self.assertEqual(r.returncode, 2)
            self.assertEqual(r.stdout, b"")
            self.assertNotIn(b"Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
