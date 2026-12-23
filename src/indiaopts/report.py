"""Offline human-readable companion to the machine-readable research archive."""

from html import escape

import pandas as pd

from .rules import D
from .run import primary
from .shared import BACK, DEMO, ROOT, SPLITS

STYLE = """
body{margin:0;background:#f6f6f0;color:#132e3d;font:16px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:32px 5%}header{border-top:5px solid #117265}
h1,h2{font-family:Georgia,serif;letter-spacing:-.03em;line-height:1.1}
h1{font-size:clamp(2rem,5vw,3.8rem);margin:18px 0}h2{font-size:2rem;margin-bottom:8px}
strong{color:#075f54}section{margin-top:42px}p{max-width:78ch}
div{overflow:auto}table{font-size:14px;border-collapse:collapse;background:#fff;width:100%;font-variant-numeric:tabular-nums}
th,td{white-space:nowrap;text-align:right;padding:9px 12px;border-bottom:1px solid #dee4e2}
th{background:#132e3d;color:white;font-weight:500}td:first-child,th:first-child{text-align:left}
tr:hover{background:#edf6f4}.eye{color:#106459;font-weight:650;letter-spacing:.12em;font-size:13px}
a{color:#005a77}small{display:block;margin-top:14px}
@media print{main{padding:0}table{font-size:10px}td,th{padding:4px}section{break-inside:avoid}}
"""


def render():
    label = "SYNTHETIC · INVENTED PRICES" if DEMO else "HISTORICAL · LOCAL INPUTS"
    sections = []
    for split, (first, last) in SPLITS.items():
        folder = BACK / split
        s = primary(pd.read_csv(folder / "summary.csv")).set_index("rule").loc[D["primary"]]
        inference = pd.read_csv(folder / "inference.csv")
        main = inference[inference.block == D["block_months"]].set_index("strategy")
        rows = []
        for name, r in s.iterrows():
            test = main.loc[name]
            p = f"{test.p_holm:.4f}" if test.eligible else "ineligible"
            rows.append(
                [
                    name,
                    f"{int(r.trades)}",
                    f"{r.total:+.2%}",
                    f"{r.max_dd:.2%}",
                    f"{r.fee_inr:,.0f}",
                    f"{r.slip_inr:,.0f}",
                    f"{r.log_excess:+.3%}",
                    p,
                ]
            )
        title = split.capitalize()
        cash = s.cash_end.iloc[0] / s.initial.iloc[0] - 1
        passive = s.passive_end.iloc[0] / s.initial.iloc[0] - 1
        columns = [
            "Rule",
            "Trades",
            "Net return",
            "Max DD",
            "Fees ₹",
            "Slippage ₹",
            "Δ log/mo",
            "Holm p",
        ]
        table = pd.DataFrame(rows, columns=columns).to_html(index=False, escape=True, border=0)
        sections.append(f"""<section><h2>{title}</h2>
<p>{first.date()} – {last.date()} &nbsp; · &nbsp; Cash <strong>{cash:+.2%}</strong>
 &nbsp; · &nbsp; Passive <strong>{passive:+.2%}</strong></p>
<div>{table}</div><small><a href="backtests/{split}/summary.csv">Summary</a> ·
<a href="backtests/{split}/inference.csv">Inference</a> ·
<a href="backtests/{split}/primary_monthly.csv">Monthly returns</a></small></section>""")
    disclaimer = (
        "The paths, fees and calendar are invented. These outcomes have no evidentiary value for market profitability."
        if DEMO
        else "These are simulated fills from locally supplied inputs. Verify rights, coverage and execution assumptions independently."
    )
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Open Indian Options Lab · {escape(label)}</title><style>{STYLE}</style></head>
<body><main><header><p class="eye">OPEN INDIAN OPTIONS LAB &nbsp; / &nbsp; {label}</p>
<h1>Can options beat cash?</h1><p><strong>{disclaimer}</strong></p>
<p>Each monthly rule starts each period with ₹1,000,000. Net return covers the entire period.
Max DD measures drawdown from the running peak of daily account value.
Δ log/mo is the mean monthly log return above cash. The one-sided test uses
three-month blocks and Holm adjustment across twelve rules.</p></header>
{"".join(sections)}
<section><h2>Read the ledger</h2><p>Inspect skipped trades, stale marks and capital shortfalls
before interpreting the returns. Trade counts include both sleeves of the blend.
All fees and slippage are modeled. A small p-value alone cannot establish that an order could be executed.</p>
<p><a href="lock.json">Run lock</a> · <a href="completed.json">Result manifest</a> ·
<a href="diagnostics/rank_stability.csv">Pre-test ranking stability</a></p></section>
</main></body></html>"""
    (ROOT / "report.html").write_text(html, encoding="utf-8")
