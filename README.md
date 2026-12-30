# Chunk Locus

**A chunk can match the source perfectly and still point at the wrong paragraph.**

Check source offsets **before** embedding an ordered batch of overlapping RAG chunks. Chunk Locus finds every location consistent with the whole batch and distinguishes certain omissions from ambiguous coverage. No model, network or dependencies required.

[Quick start](#quick-start) · [Python API](#python-api) · [Algorithm](#algorithm) · [中文说明](#中文说明)

![Three valid placements of two repeated windows. One character is missing in every placement.](example.svg)

In the [demo](demo.json), two identical windows compete for three occurrences. Checking only the earliest and latest placements makes the center look safe. Another valid placement skips it. The `X` at offset 11 is missing in **every** interpretation.

## Quick start

Use Python 3.10 or newer.

```sh
git clone https://github.com/HENGXINMAO/chunk-locus.git
cd chunk-locus
python chunk_locus.py demo.json
python chunk_locus.py demo.json --html > report.html
```

Both commands intentionally return **1** on this fixture. Open the self-contained report in a browser, or read the JSON output in CI. Pass `-` for a UTF-8 input on stdin. When redirecting raw HTML on Windows, use PowerShell 7.4+ or a byte-preserving shell.

| Exit | Meaning |
| --- | --- |
| 0 | Unique placement with full source coverage |
| 1 | Ambiguous, impossible or incomplete coverage |
| 2 | Invalid input, resource limit or I/O problem |

The default gate is strict. If your splitter intentionally discards separators, use the Python result to apply a project-specific rule to the reported intervals.

## Python API

```python
from chunk_locus import audit

result = audit({"source": "aaaaaa", "chunks": ["aaa"] * 4})
assert result["ok"]
assert result["witnesses"]["earliest"] == [0, 1, 2, 3]

# A browser reported a position inside a UTF-16 surrogate pair.
bad = audit({"unit": "utf16", "source": "🎧海",
             "chunks": ["🎧", {"text": "海", "start": 1}]})
assert bad["chunks"][1]["issue"] == "inside_character"
assert bad["without_anchors"]["forced_starts"] == [0, 2]
```

To check an existing splitter, retain the original text and preserve the splitter's output order. For example, turn each Haystack-like object into `{"text": doc.content, "start": doc.meta["split_idx_start"]}` when a start is available. Use the plain string to audit a chunk with no offset.

### Contract

- One nonempty `source` string. The `chunks` array accepts nonempty strings or objects with `text` and an optional integer `start`. An explicit start pins the chunk to that position. Omit the key to leave it free.
- Choose `unit` from `codepoint` (default), `utf8` bytes or `utf16` code units. All coordinates and limits use this unit. Offsets are zero-based. Intervals are half-open.
- Both starts and ends must increase strictly. Adjacent chunks may touch, overlap or have a gap. Optional nonnegative `max_overlap` and `max_gap` apply only between neighbors. Set `max_gap` to 0 for contiguous sliding windows.
- Exact matching only. Preserve whitespace, line endings and Unicode normalization. This contract excludes nested fragments, unordered retrieval results, token indices and generated summaries. For transformed text, first supply the exact text visible to the splitter.
- CLI limit of 8 MiB. The core accepts up to 500,000 source code points, 2,000 chunks and 250,000 literal occurrences counting each chunk separately, before pinning. Integers must fit the JavaScript safe integer range.

### Reading the result

`status` is `unique`, `ambiguous` or `impossible`. Each chunk has a raw `literal_count` and a list of globally feasible `starts`. Arbitrary choices from different rows may be incompatible. The `earliest` and `latest` witnesses each give one complete alignment. Coverage partitions the source into `always`, `sometimes` and `never` covered intervals.

An impossible input has null coverage and no witnesses. Inspect the zero-based `first_infeasible_prefix_end` to find the earliest broken prefix. A missing literal, invalid boundary, wrong text or incompatible ordering is reported per chunk. If removing **all** claimed offsets restores feasibility, `without_anchors.forced_starts` shows positions forced by text and order alone. A null entry remains ambiguous. These are diagnostic hints. The input stays untouched.

The CLI emits positions and counts only. Lengths and structure may still be sensitive. Keep confidential inputs and reports out of public builds.

## Algorithm

1. Find overlapping literal occurrences of each distinct chunk, including repeated matches within a single word. Translate indices at character boundaries into the requested unit.
2. Build a layer of candidate starts per chunk. For successive lengths L and M, a valid displacement is between `max(1, L - M + 1, L - max_overlap)` and `L + max_gap`. Drop the optional constraints if absent. Binary searches filter forward-reachable then backward-reachable starts.
3. Every remaining vertex belongs to a complete path. Any valid edge between surviving vertices joins a valid prefix to a valid suffix. The coordinate-wise minimum and maximum starts are themselves valid witnesses because the bounds are difference constraints.
4. Union the intervals of surviving vertices to obtain possible coverage. To find possible omissions, union feasible leading and trailing gaps and the furthest valid skip from each surviving vertex. All shorter skips from that vertex are contained in the longest one. Complementing the two unions yields the exact three-way partition.

After literal discovery, C total candidates require O(C log C) time and O(C) auxiliary space for filtering and interval operations. This avoids enumerating exponentially many alignments.

### Verification

Run `python -m unittest -v`. The suite compares 3,500 seeded small examples against a Cartesian-product oracle, including full per-coordinate coverage, feasible starts and witnesses. It also exercises a case with 100 identical chunks and 500 possible starts, Unicode boundaries, dense overlapping literals, CLI exit codes and source-free reporting.

Historical examples motivating this check include [Haystack #12281](https://github.com/deepset-ai/haystack/issues/12281), [Haystack #13806](https://github.com/deepset-ai/haystack/issues/13806) and [LangChain #17642](https://github.com/langchain-ai/langchain/issues/17642). The fixtures here are synthetic. No current behavior of these libraries is assumed.

## 中文说明

Chunk Locus 在向量入库前检查文本块与原文的位置关系。它会同时考虑整批切片顺序、重叠上限和已知偏移量，标出必然覆盖、可能覆盖和必然遗漏的区间。重复文本无法唯一定位时会保留多解。UTF-8 字节、UTF-16 码元和 Unicode 码点可选。

运行 `python chunk_locus.py demo.json --html > report.html` 生成离线报告。示例故意包含歧义和漏字，退出码为 1。工具要求切片是按原文顺序排列的连续子串，起点和终点都严格递增。未做语义匹配或自动修复。

[MIT](LICENSE) · HENGXINMAO
