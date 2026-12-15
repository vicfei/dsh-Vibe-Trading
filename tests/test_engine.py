#!/usr/bin/env python3
"""Hermetic engine tests — no LLM, no network. Synthetic klines only.
Run: python3 tests/test_engine.py   (exits non-zero on any FAIL)"""
import datetime as dt
import math, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import market_data as md
import vibe_research as vr

FAILS = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        FAILS.append(name)


def synth(n=320, base=100.0, amp=0.15, period=60, vol=1000.0):
    """sine-wave prices → guaranteed SMA20/60 crossings; contiguous daily dates"""
    rows, d = [], dt.date(2025, 1, 1)
    for i in range(n):
        price = base * (1 + amp * math.sin(2 * math.pi * i / period))
        rows.append((d.isoformat(), price * 0.99, price, price * 1.01, price * 0.98,
                     vol + (i % 7) * 50))
        d += dt.timedelta(days=1)
    return rows


rows = synth()
c = md.closes(rows)

# 1. stats_block full window: numeric fields present and finite
st = md.stats_block(rows, "t")
for k in ("last", "ret20", "ret60", "vol30", "dd_from_120d_peak", "vol_z20"):
    v = st[k]
    check("stats %s numeric" % k, isinstance(v, (int, float)) and math.isfinite(v))
check("above_sma60 is bool", isinstance(st["above_sma60"], bool))

# 2. honest-unavailable on short windows
st30 = md.stats_block(rows[:30], "t")
check("ret60 unavailable with reason", isinstance(st30["ret60"], dict) and "61" in st30["ret60"]["unavailable"])
check("dd unavailable with reason", isinstance(st30["dd_from_120d_peak"], dict) and "121" in st30["dd_from_120d_peak"]["unavailable"])
check("sma60 posture unavailable", isinstance(st30["above_sma60"], dict))

# 3. win-rate honesty: small samples unavailable
check("win_rate <10 trades unavailable", isinstance(md._win_rate([0.1] * 4), dict)
      and "4 trades < 10" in md._win_rate([0.1] * 4)["unavailable"])
check("win_rate >=10 trades numeric", md._win_rate([0.1] * 9 + [-0.2]) == 0.9)

# 4. backtest: structure + OOS discipline + compounding regression (M0 bug)
bt = md.sma_cross_backtest(rows)
check("backtest has train/holdout", "train" in bt and "holdout" in bt)
check("oos note states a priori", "a priori" in bt["oos_note"] and "does not select" in bt["oos_note"])
check("sine wave produces trades", bt["trades"] >= 2)
if bt["trade_returns"]:
    expected = math.prod(1 + r for r in bt["trade_returns"]) - 1
    check("compounding = prod(1+r)-1 (M0 regression)", abs(bt["sum_strategy"] - expected) < 1e-9)
    check("compounding != sum(1+r)-1 artifact", abs(bt["sum_strategy"] - (sum(1 + r for r in bt["trade_returns"]) - 1)) > 1e-6)
spans = bt["train"]["span"] + bt["holdout"]["span"]
check("segment spans populated", all(spans))
check("train+holdout trades == total", bt["train"]["trades"] + bt["holdout"]["trades"] == bt["trades"])

# 5. coverage gaps: >10 calendar-day jumps reported, contiguous not
check("no gaps on contiguous series", md.coverage_gaps(rows) == [])
gappy = [r for r in rows[:100]] + [r for r in rows[110:]]
g = md.coverage_gaps(gappy)
check("11-day jump detected", len(g) == 1 and g[0]["calendar_days"] == 11)

# 6. renderer + i18n safety
check("f() renders unavailable", vr.f({"unavailable": "why so"}, "{:+.1%}") == "n/a (why so)")
check("f() renders number", vr.f(0.156, "{:+.1%}") == "+15.6%")
try:
    vr.t("plan_prompt")
    check("t() never formats prompts (JSON braces safe)", True)
except (KeyError, IndexError, ValueError):
    check("t() never formats prompts (JSON braces safe)", False)
for lang in ("en", "zh"):
    vr.LANG = lang
    check("bt_train renders in %s" % lang, "a→b" in vr.t("bt_train", span="a→b", trades=1, sumret="+1%", bh="+2%"))
vr.LANG = "en"

# 7. SVG card carries the source metadata line
meta = {"source": "t", "adjustment": "qfq", "date_range": ["a", "b"], "bars": 3, "requested_bars": 4, "coverage_gaps": []}
svg = md.svg_chart(rows, "t", meta)
check("svg carries source line", "source t · qfq" in svg and "3/4 bars" in svg)

# 8. versioned artifacts: append-only revisions + deterministic diff (V2)
import tempfile
import artifacts as art
with tempfile.TemporaryDirectory() as td:
    os.environ["VIBE_TRAILS_DIR"] = td
    try:
        base_trail = {"schema": "research-trail/1", "question": "q1", "plan": {"plan": "p"},
                      "datasets": {"sym": {"source": "t", "adjustment": "qfq", "date_range": ["a", "b"],
                                           "bars": 10, "requested_bars": 320, "coverage_gaps": []}},
                      "stats": {"sym": {"label": "sym", "last": 100.0, "ret20": 0.05,
                                        "ret60": {"unavailable": "needs >= 61 closes, got 30"},
                                        "above_sma60": True, "vol30": 0.2,
                                        "dd_from_120d_peak": -0.1, "vol_z20": 0.5}},
                      "backtests": {"sym": {"trades": 2, "sum_strategy": 0.1, "win_rate": {"unavailable": "2 trades < 10 minimum"},
                                            "buy_hold_260d": 0.05, "trade_returns": [0.05, 0.05],
                                            "train": {}, "holdout": {}, "oos_note": "apriori"}},
                      "findings": "same findings text", "_html": "<html>r1</html>"}
        rev1, _ = art.save("Demo Kit", dict(base_trail))
        import copy
        t2 = copy.deepcopy(base_trail)
        t2["stats"]["sym"]["ret20"] = 0.08
        t2["stats"]["sym"]["ret60"] = 0.20
        t2["backtests"]["sym"]["trades"] = 3
        t2["backtests"]["sym"]["sum_strategy"] = 0.12
        t2["findings"] = "rewritten findings"
        t2["_html"] = "<html>r2</html>"
        rev2, _ = art.save("Demo Kit", t2)
        check("revisions append 1,2", (rev1, rev2) == (1, 2))
        _, ta = art.load("demo-kit", 1)
        check("append-only: r1 unchanged", ta["stats"]["sym"]["ret20"] == 0.05
              and isinstance(ta["stats"]["sym"]["ret60"], dict)
              and "_html" not in ta)
        d = art.diff_trails(ta, art.load("demo-kit", 2)[1])
        check("diff: numeric delta", "ret20: " in d and "Δ" in d)
        check("diff: became available", "became available" in d)
        check("diff: backtest trades", "backtest.trades" in d and "2 → 3" in d)
        check("diff: findings rewritten note", "findings rewritten" in d)
        listed = art.list_artifacts()
        check("list shows demo-kit r2", listed and listed[0]["name"] == "demo-kit" and listed[0]["revisions"] == 2)
        meta2, tb = art.load("demo-kit", 2)
        md_out = art.export_markdown(meta2, tb)
        check("export markdown carries revision", "revision r2" in md_out and "not investment advice" in md_out)
    finally:
        os.environ.pop("VIBE_TRAILS_DIR", None)

# 9. indicator library known-answer checks (V3.2)
up = [100.0 * (1.01 ** i) for i in range(40)]
check("rsi monotonic-up = 100", md.rsi(up, 14) == 100.0)
check("rsi short series None", md.rsi(up[:10], 14) is None)
flat = [100.0] * 40
check("macd hist flat = 0", abs(md.macd(flat)[2][-1]) < 1e-9)
check("pearson self = 1", abs(md.pearson(up[1:], up[1:]) - 1.0) < 1e-9)
a = [1, 2, 3, 4, 5]
b = [5, 4, 3, 2, 1]
check("pearson inverse = -1", abs(md.pearson(a, b) + 1.0) < 1e-9)
def _cum(rets):
    out, p = [100.0], 100.0
    for r in rets:
        p *= (1 + r)
        out.append(p)
    return out


rx = [0.01 * ((i % 5) - 2) for i in range(80)]
cm = md.corr_matrix({"x": _cum(rx), "y": _cum([-r for r in rx])})
check("corr matrix inverse pair", abs(cm["x"]["y"] + 1.0) < 1e-9)

# 10. rank_syms: unavailable ranks last, deterministic (V3.1)
rstats = {"aaa": {"ret20": 0.02}, "zzz": {"ret20": 0.09}, "bad": {"ret20": {"unavailable": "x"}}, "ccc": {"ret20": -0.01}}
check("rank desc with unavailable last", md.rank_syms(rstats, "ret20") == ["zzz", "aaa", "ccc", "bad"])
check("rank all-unavailable deterministic", md.rank_syms({"b": {"ret20": {"unavailable": "1"}}, "a": {"ret20": {"unavailable": "2"}}}, "ret20") == ["a", "b"])


# ── US channel ladder (P0): mapping, prefix probing, honest failure ─────────
import json as _json

def _fake_get(payload_by_url):
    def fake(url, referer=None, timeout=15):
        for frag, payload in payload_by_url.items():
            if frag in url:
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise AssertionError("unexpected url " + url)
    return fake

_sina_rows = [{"d": f"2026-11-{i:02d}", "o": 10 + i, "h": 11 + i, "l": 9 + i, "c": 10.5 + i, "v": 1000 + i} for i in range(1, 31)]
_orig_get = md._get
md._get = _fake_get({"US_MinKService": _json.dumps(_sina_rows).encode()})
rows, m = md._kline_sina_us("usTEST")
check("sina row mapping (date,o,c,h,l,v)", rows[0] == ("2026-11-01", 11, 11.5, 12, 10, 1001))
check("sina meta names source", m["source"] == "sina-usdailyk")

_em_empty = _json.dumps({"data": {"klines": []}}).encode()
_em_hit = _json.dumps({"data": {"klines": [f"2026-11-{i:02d},10,10.5,11,9.5,100" for i in range(1, 31)]}}).encode()
md._get = _fake_get({"secid=105.": _em_empty, "secid=106.": _em_hit})
rows, m = md._kline_eastmoney_us("usTEST")
check("eastmoney probes prefixes 105→106", m["source"] == "eastmoney-push2his(106)" and rows[0][2] == 10.5)

# ladder: tencent boundary-garbage (2 rows) → sina refuses <30 → eastmoney 105 empty, 106 serves
md._get = _fake_get({
    "usfqkline": _json.dumps({"data": {"usTEST": {"qfqday": [["2026-12-10", "1", "1", "1", "1", "1"], ["2026-12-11", "1", "1", "1", "1", "1"]]}}}).encode(),
    "US_MinKService": _json.dumps([{"d": f"2026-11-{i:02d}", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for i in range(1, 6)]).encode(),
    "secid=105.": _em_empty, "secid=106.": _em_hit})
rows, m = md.kline("usTEST")
check("ladder falls through tencent→sina→eastmoney", m["source"] == "eastmoney-push2his(106)")
check("channel_failures records both earlier misses",
      [f["channel"] for f in m["channel_failures"]] == ["_kline_tencent", "_kline_sina_us"])

# all channels down → aggregate honest error
md._get = _fake_get({"x": Exception("net down")})
try:
    md.kline("usTEST")
    check("all-channels-down raises aggregate", False)
except ValueError as e:
    check("all-channels-down raises aggregate", "all kline channels failed" in str(e))
md._get = _orig_get


# ── committee bridge + watchlist (P1): pure pieces, hermetic ────────────────
import json as _j2, tempfile as _tf, os as _os
_wl = {"us": ["NVDA", "BRK.B"], "cn": ["600519", "000001", "430047", "sh601318"]}
_p = _tf.mktemp(suffix=".json"); open(_p, "w").write(_j2.dumps(_wl))
syms, skipped = vr.watchlist_symbols(_p)
check("watchlist mapping (us prefix, dotted ticker, sh/sz by first digit)",
      syms == ["usNVDA", "usBRK.B", "sh600519", "sz000001", "sh601318"])
check("watchlist bj refused honestly", skipped == ["430047 (bj not supported yet)"])
_os.environ["TRADINGAGENTS_BIN"] = "/bin/echo"
_cmd = vr.committee_cmd("/tmp/t.json", "sh600519", "all")
check("committee builder passes trail as --data with --save",
      _cmd == ["/bin/echo", "--ticker", "sh600519", "--data", "/tmp/t.json", "--save", "--guests", "all"])


# ── factor DSL (V4): safety, math, walk-forward, honest-unavailable ─────────
import factor as F

_bad_ok = []
for _bad in ["__import__('os')", "close.__class__", "open('x')", "close[0]",
             "lambda x: x", "unknown_field + 1", "ts_mean(close)", "close if close else 1"]:
    try:
        F.parse(_bad); _bad_ok.append(_bad)
    except (ValueError, SyntaxError):
        pass
check("factor DSL rejects unsafe/unknown (8 exprs)", not _bad_ok)

_xs = [1.0, 2.0, 3.0, 4.0, 5.0]
check("ts_mean window", F.ts_mean(_xs, 3) == [None, None, 2.0, 3.0, 4.0])
check("ts_delta window", F.ts_delta(_xs, 2) == [None, None, 2.0, 2.0, 2.0])
check("ts_rank top", F.ts_rank(_xs, 3)[-1] == 1.0)
check("None propagates through warmup", F.ts_mean([1.0, None, 3.0, 4.0, 5.0], 2)[1] is None)
_ev = F.parse("(close - ts_mean(close, 3)) / ts_mean(close, 3)")
_out = _ev({"close": [10.0, 11.0, 12.0, 13.0, 14.0]})
check("expression end-to-end math", _out[:2] == [None, None] and abs(_out[4] - (14 - 13) / 13) < 1e-12)
check("rank ties average", F._ranks([1.0, 1.0, 2.0]) == [1.5, 1.5, 3.0])
check("pearson inverse", abs(F.pearson([1, 2, 3], [3, 2, 1]) + 1.0) < 1e-12)

# pipeline: mocked klines → unavailable verdict under MIN_SYMBOLS, split order above it
def _mk_kline(seed):
    def fake(sym):
        s0 = seed + sum(ord(c) for c in sym)  # vary per symbol — a cross-section of identical paths is degenerate
        rows, d = [], dt.date(2026, 1, 1)
        p = 100.0 + s0
        for i in range(180):
            p *= 1 + 0.01 * math.sin((i + s0 * 7) / 5.0)
            rows.append((d.isoformat(), p, p, p * 1.01, p * 0.99, 1000 + (i % 5) * 10))
            d += dt.timedelta(days=1)
        meta = {"source": "synthetic-test", "adjustment": "n/a", "symbol": sym, "bars": len(rows),
                "requested_bars": 320, "date_range": [rows[0][0], rows[-1][0]],
                "fetched_at": "2026-12-14T00:00:00+00:00", "coverage_gaps": []}
        return rows, meta
    return fake

_orig_kline = md.kline
md.kline = _mk_kline(1)
_r = F.run_factor("ts_delta(close,5)/ts_mean(volume,20)", ["a", "b"], 5)
check("factor under MIN_SYMBOLS → honest unavailable", "verdict" in _r and "unavailable" in _r["verdict"])
md.kline = _mk_kline(2)
_r = F.run_factor("ts_delta(close,5)/ts_mean(volume,20)",
                  ["a", "b", "c", "d", "e", "f", "g"], 5)
check("factor run splits train<test by date",
      _r["in_sample"]["window"][1] < _r["out_of_sample"]["window"][0]
      and _r["in_sample"]["n_dates"] + _r["out_of_sample"]["n_dates"] == _r["cross_sections"])
check("factor run carries per-symbol source metadata",
      all("source" in v for v in _r["sources"].values()))
md.kline = _orig_kline

# ── stage 0: non-overlap sampling, within-group z, quantile NAV ─────────────
import datetime as _dt
import combine as C


def _mk_frames(n_syms=6, n_days=30, seed=0):
    """frames straight from lists — same shape build_frame produces."""
    dates = [(_dt.date(2026, 1, 1) + _dt.timedelta(days=i)).isoformat() for i in range(n_days)]
    frames = {}
    for k in range(n_syms):
        p = 100.0 + k * 10 + seed
        closes = [p * (1 + 0.001 * ((i * 7 + k * 3) % 11 - 5)) for i in range(n_days)]
        frames[f"s{k}"] = {"close": closes, "open": closes, "high": closes, "low": closes,
                           "volume": [1000.0 + i for i in range(n_days)],
                           "vwap": closes, "ret": [None] + [0.001] * (n_days - 1),
                           "_dates": dates}
    return frames, dates


_fr, _dates = _mk_frames()
_zs = {s: {d: 0.01 * j + 0.003 * k for j, d in enumerate(_dates)} for k, s in enumerate(_fr)}
_ic5 = F.ic_series(_fr, _zs, 5)
_elig = len(_dates) - 5                      # last 5 dates lack a full forward window
check("h=5 non-overlap keeps every 5th eligible date (end-anchored)",
      len(_ic5) == len([p for p in range(_elig) if (_elig - 1 - p) % 5 == 0]))
check("h=1 keeps every eligible date", len(F.ic_series(_fr, _zs, 1)) == len(_dates) - 1)

_fr6, _d6 = _mk_frames(n_syms=6)
_zg, _, _ = F.factor_series(_fr6, lambda env: env["close"],
                            groups={"s0": "g1", "s1": "g1", "s2": "g2", "s3": "g2", "s4": "g3"})
_mid = _d6[5]
check("group z pair is ±1 within group",
      abs(abs(_zg["s0"][_mid]) - 1.0) < 1e-9 and abs(_zg["s1"][_mid] + _zg["s0"][_mid]) < 1e-9)
check("group z: lone-member group stays NaN", _mid not in _zg["s4"])
check("group z: unlabeled symbol stays NaN", _mid not in _zg["s5"])

_frq, _dq = _mk_frames(n_syms=6)
for k, s in enumerate(_frq):   # next-day return = +0.5% per rank step
    _frq[s]["close"] = [100.0 * (1 + 0.005 * k) ** i for i in range(len(_dq))]
_zsq = {s: {_d: float(k) for _d in _dq} for k, s in enumerate(_frq)}
_qb = F.quantile_nav(_frq, _zsq, 2)
check("quantile NAV monotone on perfect ranking",
      _qb["final_nav"]["Group_2"] > _qb["final_nav"]["Group_1"] and _qb["long_short_spread"] > 0)

# ── stage 1: combine weight-table contract ───────────────────────────────────
_tl = [(_dt.date(2026, 1, 1) + _dt.timedelta(days=i)).isoformat() for i in range(40)]
_icmap = {"good": [{"date": _tl[p], "ic": 0.6} for p in range(0, 40, 2)],
          "bad":  [{"date": _tl[p], "ic": -0.4} for p in range(0, 40, 2)]}
_w = C._walk_forward_weights(_icmap, _tl, method="ic", horizon=5, window=None,
                             min_periods=2, rebalance=10)
_a30 = _w.get(30)
check("ic weights: sign preserved (negative-IC factor earns a negative weight)",
      _a30 is not None and _a30["good"] > 0 and _a30["bad"] < 0
      and abs(_a30["good"]) + abs(_a30["bad"]) - 1.0 < 1e-9)
# IC at timeline position 28 = one sample BEFORE anchor 30: with h=5 embargo (p-1-1)
# the cutoff is position ≤ 28, so 28 is inside the window and DOES move the weight;
# the embargo check is that position 29 (≤ p-1 but > p-2) never enters.  Odd positions
# carry no IC here, so prove the boundary with the anchor at 31 (odd? no) — instead
# verify structurally: rebuild with the last pre-anchor IC changed at 28 vs unchanged.
_ic3 = {"good": _icmap["good"],
        "bad":  [{"date": _tl[p], "ic": -0.4 if p < 28 else -0.95} for p in range(0, 40, 2)]}
_w3 = C._walk_forward_weights(_ic3, _tl, method="ic", horizon=5, window=None,
                              min_periods=2, rebalance=10)
check("walk-forward weights react to ICs inside the embargoed window (sanity)",
      _w3.get(30) is not None and abs(_w3[30]["bad"] - _w[30]["bad"]) > 1e-6)
_ic4 = {"good": _icmap["good"],
        "bad":  [{"date": _tl[p], "ic": -0.4 if p < 30 else -0.95} for p in range(0, 40, 2)]}
_w4 = C._walk_forward_weights(_ic4, _tl, method="ic", horizon=5, window=None,
                              min_periods=2, rebalance=10)
check("embargo: the IC AT the anchor position (p, not ≤ p-2) never enters the estimate",
      _w4.get(30) is not None and abs(_w4[30]["bad"] - _w[30]["bad"]) < 1e-12)

try:
    C.load_weights('{"a": 1}', ["a", "b"])
    _werr = False
except ValueError:
    _werr = True
check("explicit weights must cover every expr exactly", _werr)

_zbl = {"A": {"s": {"d": 0.8}}, "B": {"s": {"d": None}}}
check("per-cell renormalisation: single available factor owns the cell",
      abs(C._blend_cell(_zbl, {"A": 0.5, "B": 0.5}, "s", "d") - 0.8) < 1e-12)
check("per-cell renormalisation: equal weights average when both present",
      abs(C._blend_cell({"A": {"s": {"d": 0.8}}, "B": {"s": {"d": 0.2}}},
                        {"A": 0.5, "B": 0.5}, "s", "d") - 0.5) < 1e-12)
check("per-cell renormalisation: nothing available → None",
      C._blend_cell({"A": {"s": {}}}, {"A": 1.0}, "s", "d") is None)

md.kline = _mk_kline(3)
_res = C.run_combine(["close/ts_mean(close,3)", "close/ts_delta(close,10)"],
                     ["a", "b", "c", "d", "e", "f", "g"], 5, method="equal", rebalance=10)
check("combine renders a composite with 70/30 split + quantile block",
      "in_sample" in _res and "out_of_sample" in _res and "quantile_backtest" in _res
      and _res["cross_sections"] >= F.MIN_DATES)
_res2 = C.run_combine(["close/ts_mean(close,3)"], ["a", "b", "c"], 5)
check("combine refuses a single expression honestly", "verdict" in _res2)
import io as _io, contextlib as _cl
_b2 = _io.StringIO()
with _cl.redirect_stdout(_b2):
    C.render(_res2)
check("combine render survives the early-unavailable verdict (no KeyError)",
      "UNAVAILABLE" in _b2.getvalue())

# positions: counts and no long/short overlap
_comp = {"a": {"d": 1.0}, "b": {"d": 0.5}, "c": {"d": 0.0}, "d": {"d": -0.5}, "e": {"d": -1.0}}
_pos = C._positions(_comp, ["d"], top_n=2, bottom_n=2, rebalance=1)
check("positions: exact counts, disjoint sides",
      len(_pos["latest"]["longs"]) == 2 and len(_pos["latest"]["shorts"]) == 2
      and not set(_pos["latest"]["longs"]) & set(_pos["latest"]["shorts"]))

# multiple-testing helpers
check("expected_max_ir n=2 σ=1 ≈ sqrt(2 ln 2)",
      abs(F.expected_max_ir(2, 1.0) - math.sqrt(2 * math.log(2))) < 1e-12)
check("expected_max_ir refuses n<2 / σ≤0",
      F.expected_max_ir(1, 1.0) is None and F.expected_max_ir(5, 0.0) is None)
_dp1 = F.deflated_psr(0.3, 0.1, 100, 0.0, 3.0)
_dp2 = F.deflated_psr(0.2, 0.1, 100, 0.0, 3.0)
check("deflated_psr monotone in SR (Gaussian case)", isinstance(_dp1, float) and _dp1 > _dp2 > 0.5)
check("deflated_psr honest None on degenerate skew/kurt", F.deflated_psr(1.0, 0.0, 50, 2.0, 1.0) is None)

# batch scan through the engine dispatcher (argv whitelist + subparser path)
import io, contextlib
_scan = F.run_scan(["close/ts_mean(close,3)", "-close/ts_mean(close,3)", "close/ts_delta(close,10)"],
                   ["a", "b", "c", "d", "e", "f", "g"], 5)
check("scan: 3 rows + applicable multiple-testing block",
      len(_scan["rows"]) == 3 and _scan["multiple_testing"]["applicable"]
      and isinstance(_scan["multiple_testing"]["expected_max_icir_under_null"], float))
_argv = sys.argv
sys.argv = ["prog", "combine", "--expr", "close/ts_mean(close,3)", "--expr", "close/ts_delta(close,10)",
            "--symbols", "a,b,c,d,e,f,g", "--method", "ic", "--rebalance", "10", "--min-periods", "5"]
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    vr.main()
sys.argv = _argv
check("dispatch: `combine` subcommand renders through the engine",
      "# combine:" in _buf.getvalue())
md.kline = _orig_kline

print("result:", "GREEN" if not FAILS else "RED (%d)" % len(FAILS))
sys.exit(1 if FAILS else 0)
