#!/usr/bin/env python3
"""Factor workshop (V4): a safe expression DSL over OHLCV → deterministic
factor values → quick IC backtest with walk-forward (train/test reported
separately, OOS discipline inherited from V1.4).

Design contract:
- The expression is parsed with `ast` and evaluated against a strict
  whitelist — no attribute access, no subscripts, no lambdas, no name that
  isn't a base field or a whitelisted function. Anything else is refused
  with the offending node named.
- Series are lists aligned to the symbol's trading dates; warmup windows are
  None and propagate through arithmetic (honest undefined, never 0).
- The final factor is cross-sectionally z-scored per date across symbols
  (reported as factor value) — within-group when --groups maps symbols to
  labels (unlabeled and degenerate groups stay NaN, no global fallback);
  IC = Spearman rank correlation vs forward `--horizon`-session returns,
  computed per date on the shared calendar. horizon > 1 samples forward
  returns NON-OVERLAPPING, end-anchored: overlapping h-day windows share
  h-1 sessions, autocorrelate adjacent ICs and inflate the naive t by
  ~sqrt(h) — every h-th eligible date keeps the t-stat honest.
- Walk-forward: the shared timeline splits 70/30 by date; train (in-sample)
  and test (out-of-sample) stats are reported side by side, never blended.
- Quantile layered backtest (Group_1..N equal-weight NAV on next-day
  returns) is attached as an in-sample descriptive.
- Repeated --expr switches to batch scan: each expression is screened on
  the same panel and the report adds a multiple-testing block — the best
  ICIR out of N is the max of N draws, so it is deflated against the
  expected max under a null (Bailey–López de Prado PSR convention:
  per-observation statistic, non-excess kurtosis).
- Cross-sections with fewer than MIN_SYMBOLS valid symbols are skipped and
  counted; below MIN_DATES valid cross-sections the whole verdict becomes
  {"unavailable": reason} — same honesty contract as every other field.
- Zero LLM calls: numbers from code only.

Usage:
  python3 scripts/factor.py --expr "ts_delta(close,5)/ts_mean(volume,20)" \
      --symbols sh600519,sz000001,sh601318,sh600036,sh000300 --horizon 5
  python3 scripts/factor.py --expr A --expr B --expr C --symbols ...      # batch scan
"""
import argparse, datetime as dt, json, math, sys, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_data as md

MIN_SYMBOLS = 5   # cross-sections smaller than this are skipped, counted
MIN_DATES = 20    # below this many valid cross-sections the verdict is unavailable
FIELDS = ("open", "high", "low", "close", "volume", "vwap", "ret")


# ── safe expression evaluator ────────────────────────────────────────────────

def ts_map(fn, *series):
    """apply fn elementwise; None propagates"""
    out = []
    for vals in zip(*series):
        out.append(None if any(v is None for v in vals) else fn(*vals))
    return out


def ts_mean(xs, n):
    return [None if i < n - 1 or any(xs[i - k] is None for k in range(n))
            else sum(xs[i - n + 1:i + 1]) / n for i in range(len(xs))]


def ts_std(xs, n):
    m = ts_mean(xs, n)
    out = [None] * len(xs)
    for i in range(len(xs)):
        if m[i] is not None:
            w = xs[i - n + 1:i + 1]
            mu = m[i]
            out[i] = math.sqrt(sum((x - mu) ** 2 for x in w) / n)
    return out


def ts_delta(xs, n):
    return [None if i < n or xs[i] is None or xs[i - n] is None else xs[i] - xs[i - n]
            for i in range(len(xs))]


def ts_rank(xs, n):
    out = [None] * len(xs)
    for i in range(n - 1, len(xs)):
        w = [x for x in xs[i - n + 1:i + 1] if x is not None]
        if len(w) < n or xs[i] is None:
            continue
        out[i] = sorted(w).index(xs[i]) / (n - 1)
    return out


def ts_sum(xs, n):
    return [None if i < n - 1 or any(xs[i - k] is None for k in range(n))
            else sum(xs[i - n + 1:i + 1]) for i in range(len(xs))]


def ts_max(xs, n):
    return [None if i < n - 1 or any(xs[i - k] is None for k in range(n))
            else max(xs[i - n + 1:i + 1]) for i in range(len(xs))]


def ts_min(xs, n):
    return [None if i < n - 1 or any(xs[i - k] is None for k in range(n))
            else min(xs[i - n + 1:i + 1]) for i in range(len(xs))]


def ts_corr(a, b, n):
    out = [None] * len(a)
    for i in range(n - 1, len(a)):
        wa, wb = a[i - n + 1:i + 1], b[i - n + 1:i + 1]
        if any(x is None for x in wa + wb):
            continue
        ma, mb = sum(wa) / n, sum(wb) / n
        ca = [x - ma for x in wa]
        cb = [x - mb for x in wb]
        num = sum(x * y for x, y in zip(ca, cb))
        den = math.sqrt(sum(x * x for x in ca) * sum(y * y for y in cb))
        if den > 0:
            out[i] = num / den
    return out


FUNCS1 = {"abs": lambda x: abs(x), "log": lambda x: math.log(x) if x and x > 0 else None,
          "sqrt": lambda x: math.sqrt(x) if x and x >= 0 else None,
          "sign": lambda x: (x > 0) - (x < 0) if x is not None else None}
ROLLING = {"ts_mean": ts_mean, "ts_std": ts_std, "ts_delta": ts_delta, "ts_rank": ts_rank,
           "ts_sum": ts_sum, "ts_max": ts_max, "ts_min": ts_min, "ts_corr": ts_corr}


def parse(expr):
    """Compile the expression into an evaluator over a {field: series} env.
    Returns eval_fn(env) -> series. Refuses anything outside the whitelist."""
    import ast
    tree = ast.parse(expr, mode="eval")

    def ev(node, env):
        if isinstance(node, ast.Expression):
            return ev(node.body, env)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in FIELDS:
                return env[node.id]
            raise ValueError(f"unknown field {node.id!r} (allowed: {', '.join(FIELDS)})")
        if isinstance(node, ast.BinOp) and isinstance(
                node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            a, b = ev(node.left, env), ev(node.right, env)
            op = {ast.Add: lambda x, y: x + y, ast.Sub: lambda x, y: x - y,
                  ast.Mult: lambda x, y: x * y, ast.Div: safe_div, ast.Pow: safe_pow}[type(node.op)]
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                return op(a, b)
            if isinstance(a, list) and isinstance(b, list):
                return ts_map(op, a, b)
            if isinstance(a, list):
                return ts_map(lambda x: op(x, b), a)
            return ts_map(lambda y: op(a, y), b)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = ev(node.operand, env)
            if isinstance(v, (int, float)):
                return v
            return ts_map(lambda x: -x if isinstance(node.op, ast.USub) else x, v)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            args = [ev(a, env) for a in node.args]
            if name in FUNCS1 and len(args) == 1:
                v = args[0]
                return ts_map(FUNCS1[name], v) if isinstance(v, list) else FUNCS1[name](v)
            if name in ROLLING:
                if len(args) < 2 or not isinstance(args[-1], int) or isinstance(args[-1], bool) or args[-1] < 2:
                    raise ValueError(f"{name}(…, n) needs an integer window n ≥ 2")
                n = args[-1]
                sers = [a for a in args[:-1]]
                if any(isinstance(s, (int, float)) for s in sers):
                    raise ValueError(f"{name} rolls a series, not a scalar")
                return ROLLING[name](*sers, n) if len(sers) > 1 else ROLLING[name](sers[0], n)
            raise ValueError(f"unknown function {name!r} (allowed: {', '.join(sorted(FUNCS1) + sorted(ROLLING))})")
        raise ValueError(f"disallowed syntax: {type(node).__name__}")

    # eager validation: walk the tree once with a dummy env so anything
    # outside the whitelist is refused at parse time, not first evaluation
    ev(tree, {f: [1.0, 2.0, 3.0, 4.0] for f in FIELDS})
    return lambda env: ev(tree, env)


def safe_div(x, y):
    if x is None or y is None or y == 0:
        return None
    return x / y


def safe_pow(x, y):
    if x is None or y is None:
        return None
    try:
        v = x ** y
        return v if isinstance(v, (int, float)) and math.isfinite(v) else None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None


# ── frame + factor + IC ──────────────────────────────────────────────────────

def build_frame(symbols):
    """Fetch klines per symbol; build per-symbol env of aligned series on the
    symbol's own calendar (cross-sectional alignment happens on date keys)."""
    frames, metas = {}, {}
    for sym in symbols:
        rows, meta = md.kline(sym)
        frames[sym] = {
            "close": [r[2] for r in rows],
            "open": [r[1] for r in rows],
            "high": [r[3] for r in rows],
            "low": [r[4] for r in rows],
            "volume": [r[5] for r in rows],
            "vwap": [((r[1] + r[2] + r[3] + r[4]) / 4) for r in rows],
            "ret": [None] + [safe_div(rows[i][2], rows[i - 1][2]) - 1
                             if safe_div(rows[i][2], rows[i - 1][2]) is not None else None
                             for i in range(1, len(rows))],
            "_dates": [r[0][:10] for r in rows],
        }
        metas[sym] = meta
    return frames, metas


def factor_series(frames, eval_fn, groups=None):
    """Evaluate the expression per symbol; z-score cross-sectionally per date.

    With `groups` (symbol → label) the z is computed within each label group:
    unlabeled symbols and groups holding fewer than two valid values (or zero
    spread) stay NaN for that date — no fallback to the whole-cross-section
    statistic wearing a group-neutral label."""
    raw, dates = {}, {}
    for sym, env in frames.items():
        raw[sym] = eval_fn(env)
        dates[sym] = env["_dates"]
    shared = set.intersection(*(set(d) for d in dates.values())) if frames else set()
    shared = sorted(shared)
    zs = {s: {} for s in raw}
    skipped_small = 0
    for date in shared:
        idx = {s: dates[s].index(date) for s in raw}
        vals = [(s, raw[s][idx[s]]) for s in raw if idx.get(s) is not None and raw[s][idx[s]] is not None]
        if groups is not None:
            labeled = [(s, v) for s, v in vals if groups.get(s) is not None]
            if len(labeled) < MIN_SYMBOLS:
                skipped_small += 1
                continue
            buckets = {}
            for s, v in labeled:
                buckets.setdefault(groups[s], []).append((s, v))
            for members in buckets.values():
                if len(members) < 2:
                    continue  # a lone member has no within-group statistic — stays NaN
                xs = [v for _, v in members]
                mu = sum(xs) / len(xs)
                sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs))
                if sd <= 0:
                    continue
                for s, v in members:
                    zs[s][date] = (v - mu) / sd
        else:
            if len(vals) < MIN_SYMBOLS:
                skipped_small += 1
                continue
            xs = [v for _, v in vals]
            mu = sum(xs) / len(xs)
            sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs))
            for s, v in vals:
                zs[s][date] = (v - mu) / sd if sd > 0 else 0.0
    return zs, shared, skipped_small


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def pearson(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    ca, cb = [x - ma for x in a], [y - mb for y in b]
    num = sum(x * y for x, y in zip(ca, cb))
    den = math.sqrt(sum(x * x for x in ca) * sum(y * y for y in cb))
    return num / den if den > 0 else None


def ic_series(frames, zs, horizon):
    """Spearman rank IC per date: factor z vs forward `horizon`-session return.

    horizon > 1 keeps every h-th eligible date counting back from the most
    recent one (end-anchored, non-overlapping): adjacent overlapping h-day
    returns share h-1 sessions and mechanically inflate the naive-iid t-stat
    by ~sqrt(h)."""
    out = []
    dates_all = sorted(zs and next(iter(zs.values())).keys())
    for date in dates_all:
        pairs = []
        for s, series in zs.items():
            if date not in series:
                continue
            dl = frames[s]["_dates"]
            i = dl.index(date)
            j = i + horizon
            if j >= len(dl):
                continue
            c0, c1 = frames[s]["close"][i], frames[s]["close"][j]
            if c0 and c1 is not None:
                pairs.append((series[date], c1 / c0 - 1))
        if len(pairs) < MIN_SYMBOLS:
            continue
        xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
        ic = pearson(_ranks(xs), _ranks(ys))
        if ic is not None:
            out.append({"date": date, "ic": ic, "n": len(pairs)})
    if horizon > 1 and out:
        out = [row for p, row in enumerate(out) if (len(out) - 1 - p) % horizon == 0]
    return out


def ic_stats(window):
    if not window:
        return {"unavailable": "no valid cross-sections in this window"}
    ics = [w["ic"] for w in window]
    n = len(ics)
    mu = sum(ics) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in ics) / n) if n > 1 else None
    return {"n_dates": n, "mean_ic": mu, "ic_std": sd,
            "icir": (mu / sd) if sd and sd > 0 else {"unavailable": "zero IC dispersion"},
            "t_stat": (mu / (sd / math.sqrt(n))) if sd and sd > 0 else {"unavailable": "zero IC dispersion"},
            "pos_rate": sum(1 for x in ics if x > 0) / n,
            "window": [window[0]["date"], window[-1]["date"]]}


def quantile_nav(frames, zs, n_groups):
    """Equal-weight quantile layered NAV over next-day close-to-close returns.

    Group_1 = lowest factor values … Group_N = highest (equal-size chunks by
    stable rank, the last chunk absorbs the remainder); a date needs
    ≥ n_groups members with a next-session close. In-sample descriptive —
    next-day execution, no costs, no survivorship modelling."""
    dates_all = sorted(zs and next(iter(zs.values())).keys())
    group_rets = {g: [] for g in range(1, n_groups + 1)}
    used = 0
    for date in dates_all:
        members = []
        for s, series in zs.items():
            if date not in series:
                continue
            dl = frames[s]["_dates"]
            i = dl.index(date)
            if i + 1 >= len(dl):
                continue
            c0, c1 = frames[s]["close"][i], frames[s]["close"][i + 1]
            if c0 and c1 is not None:
                members.append((series[date], s, c1 / c0 - 1))
        if len(members) < n_groups:
            continue
        members.sort()
        size = len(members) // n_groups
        for g in range(n_groups):
            lo = g * size
            hi = (g + 1) * size if g < n_groups - 1 else len(members)
            rets = [m[2] for m in members[lo:hi]]
            if rets:
                group_rets[g + 1].append(sum(rets) / len(rets))
        used += 1
    navs = {}
    for g in range(1, n_groups + 1):
        nav = 1.0
        for r in group_rets[g]:
            nav *= 1 + r
        navs[f"Group_{g}"] = round(nav, 4)
    return {"n_groups": n_groups, "dates_used": used, "final_nav": navs,
            "long_short_spread": round(navs[f"Group_{n_groups}"] - navs["Group_1"], 4),
            "note": "in-sample descriptive; next-day close, equal-weight in group, no costs"}


# ── multiple-testing helpers (batch scan) ────────────────────────────────────

def _skew_kurt(xs):
    """Sample skewness and NON-excess kurtosis (population moments); the
    Bailey–López de Prado PSR denominator needs γ4 with Gaussian = 3."""
    n = len(xs)
    mu = sum(xs) / n
    m2 = sum((x - mu) ** 2 for x in xs) / n
    if m2 <= 0:
        return None, None
    m3 = sum((x - mu) ** 3 for x in xs) / n
    m4 = sum((x - mu) ** 4 for x in xs) / n
    return m3 / m2 ** 1.5, m4 / m2 ** 2


def _norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def expected_max_ir(n_trials, dispersion):
    """E[max of n iid ~N(0, σ²)] ≈ σ·sqrt(2·ln n) — first-order extreme-value
    approximation (the −lnln correction is <5% for n ≤ 10⁴; disclosed)."""
    if n_trials < 2 or dispersion is None or dispersion <= 0:
        return None
    return dispersion * math.sqrt(2 * math.log(n_trials))


def deflated_psr(sr, sr_bench, n_obs, skew, kurt):
    """Probabilistic Sharpe ratio with the benchmark raised to the expected
    max of n trials — 'this per-observation SR survives the search'. A
    non-positive PSR denominator means the sample's skew/kurtosis make the
    formula meaningless: reported as None, never guessed."""
    if n_obs < 3 or sr is None or sr_bench is None or skew is None or kurt is None:
        return None
    den = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if den <= 0:
        return None
    return _norm_cdf((sr - sr_bench) * math.sqrt(n_obs - 1) / math.sqrt(den))


def run_factor(expr, symbols, horizon, groups=None, n_groups=5):
    eval_fn = parse(expr)
    frames, metas = build_frame(symbols)
    zs, shared, skipped_small = factor_series(frames, eval_fn, groups)
    ics = ic_series(frames, zs, horizon)
    result = {"schema": "factor-run/1", "expr": expr, "symbols": symbols, "horizon": horizon,
              "forward_return_sampling": "daily" if horizon == 1 else "non_overlapping",
              "group_z": bool(groups), "cross_sections": len(ics),
              "skipped_small_cross_sections": skipped_small,
              "sources": {s: {"source": m["source"], "bars": m["bars"], "date_range": m["date_range"]}
                          for s, m in metas.items()}}
    if len(ics) < MIN_DATES:
        result["verdict"] = {"unavailable": f"only {len(ics)} valid cross-sections (need ≥{MIN_DATES}) — "
                                            "more symbols or a longer history required"}
        result["ics"] = ics
        return result
    split = int(len(ics) * 0.7)
    train, test = ics[:split], ics[split:]
    result.update({
        "in_sample": ic_stats(train), "out_of_sample": ic_stats(test),
        "latest_values": {s: (zs[s].get(ics[-1]["date"]) if ics else None) for s in symbols},
        "quantile_backtest": quantile_nav(frames, zs, n_groups),
        "ics": ics})
    return result


def run_scan(exprs, symbols, horizon, groups=None):
    """Screen N candidate expressions on one shared panel; the best ICIR is
    the max of N draws, so the report deflates it against the expected max
    under a null (multiple-testing block, applicable from N ≥ 2)."""
    frames, metas = build_frame(symbols)
    rows, ic_lists = [], {}
    for expr in exprs:
        zs, _, skipped_small = factor_series(frames, parse(expr), groups)
        ics = ic_series(frames, zs, horizon)
        ic_lists[expr] = ics
        st = ic_stats(ics)
        rows.append({"expr": expr, "n_dates": st.get("n_dates", 0),
                     "mean_ic": st.get("mean_ic"),
                     "icir": st.get("icir") if isinstance(st.get("icir"), (int, float)) else None,
                     "t_stat": st.get("t_stat") if isinstance(st.get("t_stat"), (int, float)) else None,
                     "pos_rate": st.get("pos_rate"), "skipped_small": skipped_small})
    result = {"schema": "factor-scan/1", "exprs": list(exprs), "symbols": symbols, "horizon": horizon,
              "forward_return_sampling": "daily" if horizon == 1 else "non_overlapping",
              "group_z": bool(groups), "n_trials": len(rows), "rows": rows,
              "sources": {s: {"source": m["source"], "bars": m["bars"], "date_range": m["date_range"]}
                          for s, m in metas.items()}}
    scored = [r for r in rows if isinstance(r["icir"], (int, float))]
    mt = {"applicable": False}
    if len(scored) >= 2:
        irs = [r["icir"] for r in scored]
        mu = sum(irs) / len(irs)
        disp = math.sqrt(sum((x - mu) ** 2 for x in irs) / (len(irs) - 1))
        best = max(scored, key=lambda r: r["icir"])
        emax = expected_max_ir(len(scored), disp)
        mt = {"applicable": True, "n_trials": len(scored), "best_expr": best["expr"],
              "best_icir": best["icir"], "ir_dispersion": disp,
              "expected_max_icir_under_null": emax,
              "icir_haircut": (best["icir"] - emax) if emax is not None else None,
              "note": "first-order E[max]=σ·sqrt(2 ln N); read as 'this IC-IR survives the search', "
                      "never as a realised-return Sharpe"}
        if emax is not None:
            skew, kurt = _skew_kurt([w["ic"] for w in ic_lists[best["expr"]]])
            mt["deflated_probability"] = deflated_psr(best["icir"], emax, best["n_dates"], skew, kurt)
            mt["survives_deflation"] = (mt["deflated_probability"] is not None
                                        and mt["deflated_probability"] > 0.95)
    result["multiple_testing"] = mt
    return result


def render(result):
    print(f"# factor: {result['expr']}")
    print(f"horizon {result['horizon']}d · {result['forward_return_sampling']} sampling · "
          f"{result['cross_sections']} cross-sections"
          + (" · within-group z" if result.get("group_z") else "")
          + (f" · {result['skipped_small_cross_sections']} skipped (<{MIN_SYMBOLS} symbols)" if result.get("skipped_small_cross_sections") else ""))
    if "verdict" in result:
        print(f"verdict: UNAVAILABLE — {result['verdict']['unavailable']}")
        return
    for label, key in (("in-sample (train)", "in_sample"), ("out-of-sample (test)", "out_of_sample")):
        st = result[key]
        if "unavailable" in st:
            print(f"{label}: unavailable — {st['unavailable']}")
            continue
        icir = f"{st['icir']:+.2f}" if isinstance(st.get('icir'), float) else "n/a"
        tstat = f"{st['t_stat']:+.2f}" if isinstance(st.get('t_stat'), float) else "n/a"
        print(f"{label}: {st['window'][0]} → {st['window'][1]} · n={st['n_dates']} · "
              f"mean IC {st['mean_ic']:+.4f} · ICIR {icir} · t {tstat} · pos {st['pos_rate']:.0%}")
    qb = result.get("quantile_backtest", {})
    if qb:
        navs = " · ".join(f"{k} {v:.3f}" for k, v in qb["final_nav"].items())
        print(f"quantile NAV ({qb['dates_used']} dates, in-sample): {navs} · L/S spread {qb['long_short_spread']:+.3f}")
    print("latest factor values: " + ", ".join(f"{s}={v:+.2f}" if isinstance(v, float) else f"{s}=n/a"
                                               for s, v in result["latest_values"].items()))
    print("· deterministic, zero LLM calls · numbers from code only · not investment advice")


def render_scan(result):
    print(f"# factor scan: {result['n_trials']} expressions · horizon {result['horizon']}d · "
          f"{result['forward_return_sampling']} sampling")
    for r in result["rows"]:
        if isinstance(r.get("mean_ic"), float):
            icir = f"{r['icir']:+.2f}" if isinstance(r.get("icir"), float) else "n/a"
            t = f"{r['t_stat']:+.2f}" if isinstance(r.get("t_stat"), float) else "n/a"
            print(f"  {r['expr'][:52]:<52} n={r['n_dates']:<4} mean IC {r['mean_ic']:+.4f} · ICIR {icir} · t {t}")
        else:
            print(f"  {r['expr'][:52]:<52} unavailable")
    mt = result["multiple_testing"]
    if not mt.get("applicable"):
        print("multiple-testing: n/a (fewer than 2 scored expressions)")
    else:
        dp = mt.get("deflated_probability")
        line = (f"multiple-testing: best {mt['best_icir']:+.2f} ({mt['best_expr'][:40]}) of N={mt['n_trials']} · "
                f"E[max] under null {mt['expected_max_icir_under_null']:+.2f} · haircut {mt['icir_haircut']:+.2f}")
        if isinstance(dp, float):
            line += f" · deflated P={dp:.3f} · survives: {'YES' if mt.get('survives_deflation') else 'no'}"
        print(line)
    print("· the best of N is the max of N draws — read it deflated · zero LLM calls · not investment advice")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dsh-vibe-trading factor")
    ap.add_argument("--expr", required=True, action="append",
                    help="factor expression (repeat for a batch scan with multiple-testing deflation)")
    ap.add_argument("--symbols", required=True, help="comma-separated, ≥5 for a real cross-section")
    ap.add_argument("--horizon", type=int, default=5, help="forward-return horizon in sessions (default 5)")
    ap.add_argument("--groups", metavar="JSON",
                    help="symbol→label map for within-group z-scoring (unlabeled stays NaN; no global fallback)")
    ap.add_argument("--json", action="store_true", help="dump the full result as JSON")
    args = ap.parse_args(argv)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    groups = None
    if args.groups:
        groups = json.loads(args.groups if args.groups.strip().startswith("{")
                            else open(args.groups).read())
    if len(args.expr) == 1:
        result = run_factor(args.expr[0], symbols, args.horizon, groups)
        render(result) if not args.json else print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    else:
        result = run_scan(args.expr, symbols, args.horizon, groups)
        render_scan(result) if not args.json else print(json.dumps(result, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
