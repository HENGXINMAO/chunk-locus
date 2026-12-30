"""Render computed coordinates only. No source text, chunk content or external assets."""

import json
from html import escape

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f3f2ed;color:#1f2c30;font:15px/1.55 system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:40px 30px}
header,.row,.scale{display:flex;align-items:center;justify-content:space-between;gap:16px}
header{border-bottom:1px solid #cecfc8;padding-bottom:18px}
h1,h2,p{margin:0}h1{font-size:22px;letter-spacing:-.7px}h2{font-size:18px}
header strong,.mono,summary,th,.scale{font:12px/1.5 ui-monospace,Consolas,monospace}
header strong,.mono,th{letter-spacing:.04em;text-transform:uppercase}
header strong{padding:4px 9px;background:#e6e5dc;border-radius:5px}
.lead{font-size:clamp(28px,4vw,44px);letter-spacing:-.04em;line-height:1.13;font-weight:650;margin:34px 0 10px}
p,th,.scale,footer{color:#546369}
section{background:#fffefa;padding:25px 28px;margin-top:24px;border:1px solid #ddded7;border-radius:12px}
.track{height:42px;display:block;margin:28px 0 6px;width:100%;border-radius:6px;overflow:hidden}
.scale{font-size:11px}.legend{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-top:21px}
i{width:10px;height:10px;display:inline-block;border-radius:2px;margin-right:8px}
b{font-variant-numeric:tabular-nums}
details{margin-top:17px}summary{cursor:pointer;color:#355759}
pre{background:#f6f6f1;white-space:pre-wrap;padding:12px;overflow-wrap:anywhere;font:13px/1.65 monospace}
table{border-collapse:collapse;width:100%;margin:16px 0 0;text-align:left;font-variant-numeric:tabular-nums}
th,td{padding:12px 12px 12px 0;border-bottom:1px solid #e8e9e3}
td:last-child,th:last-child{padding-right:0}td{vertical-align:top;font-size:14px}td details{margin:0}
footer{margin-top:18px;font-size:12px}.scroll{overflow-x:auto}.mono{color:#667373}.issue{color:#ab4839}
@media(max-width:600px){main{padding:18px 12px}section{padding:18px 14px}.legend{grid-template-columns:1fr;gap:4px}
header strong,.mono{font-size:10px}.lead{margin-top:25px}.row{flex-wrap:wrap;gap:6px}th,td{font-size:12px}th{font-size:10px}}
@media print{main{padding:0}body{background:white}section{break-inside:avoid}}
"""


def render(report):
    status = report["status"]
    title = {
        "ambiguous": "Several placements fit.",
        "unique": "Every chunk has one place.",
        "impossible": "No consistent placement.",
    }[status]
    size = report["length"]
    rows = report["chunks"]
    unit = {"utf8": "UTF-8 bytes", "utf16": "UTF-16 units", "codepoint": "code points"}[
        report["unit"]
    ]
    summary = {
        "ambiguous": "The same fragments can explain different source positions. Use a trusted offset to narrow the choices.",
        "unique": "The full source is covered."
        if report["ok"]
        else "The locations are unique but part of the source is missing.",
        "impossible": f"The first incompatible prefix ends at chunk #{report['first_infeasible_prefix_end']}. Coverage is undefined.",
    }[status]
    head = f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>Chunk Locus · {status}</title><style>{STYLE}</style>
    <main><header><h1>Chunk Locus</h1><strong>{len(rows)} chunks &nbsp; / &nbsp; {size} {unit}</strong></header>
    <h2 class="lead">{title}</h2><p>{summary}</p>"""
    body = []
    cov = report["coverage"]
    if cov:
        colors = {"always": "#197771", "sometimes": "#e1ab42", "never": "#c85c45"}
        names = {
            "always": "Always covered",
            "sometimes": "Sometimes covered",
            "never": "Never covered",
        }
        body.append(
            '<section><div class="row"><h2>Source coverage</h2><span class="mono">Across all placements</span></div>'
        )
        paths = []
        legend = []
        for key, intervals in cov.items():
            d = "".join(f"M{a} 0H{b}V1H{a}Z" for a, b in intervals)
            if d:
                paths.append(
                    f'<path fill="{colors[key]}" d="{d}"><title>{names[key]}</title></path>'
                )
            count = sum(b - a for a, b in intervals)
            legend.append(
                f'<div><i style="background:{colors[key]}"></i>{names[key]} · <b>{count}</b></div>'
            )
        body.append(
            f'<svg class="track" role="img" aria-label="Coverage by source offset" viewBox="0 0 {size} 1" preserveAspectRatio="none">{"".join(paths)}</svg><div class="scale"><span>0</span><span>{size}</span></div><div class="legend">{"".join(legend)}</div>'
        )
        body.append(
            "<details><summary>Exact intervals and witness paths</summary><pre>"
        )
        for key, intervals in cov.items():
            body.append(
                names[key]
                + ": "
                + (", ".join(f"[{a}, {b})" for a, b in intervals) or "—")
                + "\n"
            )
        for k, val in report["witnesses"].items():
            body.append("\n" + k.title() + ": " + json.dumps(val))
        body.append("</pre></details></section>")
    body.append(
        '<section><div class="row"><h2>Placement ledger</h2><span class="mono">Zero-based starts</span></div><div class="scroll"><table><thead><tr><th>Chunk</th><th>Literal hits</th><th>Claim</th><th>Feasible starts</th></tr></thead><tbody>'
    )
    for r in rows:
        starts = r["starts"]
        cell = ", ".join(map(str, starts)) or "—"
        if len(starts) > 6:
            cell = f"<details><summary>{len(starts)} positions</summary><pre>{cell}</pre></details>"
        if r["issue"]:
            cell = (
                '<span class="issue">'
                + escape(r["issue"].replace("_", " "))
                + "</span>"
            )
        claim = r["claimed_start"] if r["claimed_start"] is not None else "—"
        body.append(
            f"<tr><td>#{r['index']}</td><td>{r['literal_count']}</td><td>{claim}</td><td>{cell}</td></tr>"
        )
    body.append("</tbody></table></div>")
    if "without_anchors" in report:
        hint = report["without_anchors"]["forced_starts"]
        body.append(
            "<details open><summary>Forced starts if all claims are removed</summary><pre>"
            + json.dumps(hint)
            + "</pre><p>Null means the source alone cannot settle this position. Verify before replacing any offsets.</p></details>"
        )
    body.append(
        "</section><footer>Half-open ranges [start, end) · No source text embedded · Chunk Locus</footer></main></html>"
    )
    return head + "".join(body)
