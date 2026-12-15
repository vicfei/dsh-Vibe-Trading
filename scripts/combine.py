#!/usr/bin/env python3
"""Multi-factor combination (V4.1 stage 1): validated factor expressions →
one composite score, under a weight-table contract. Zero LLM, stdlib only.

Semantics distilled from the upstream combination module (HKUDS/Vibe-Trading,
MIT, pinned 4104d5a9) with one deliberate improvement: walk-forward IC/ICIR
weights observe an h-session EMBARGO the upstream lacks — an IC dated d
consumes forward returns through ~d+h, so using it for a weight dated before
that leaks the evaluation period into the signal.

Contract:
- every input factor is z-scored cross-sectionally per date first
  (within-group when --groups maps symbols to labels);
- weights come from exactly one of: 'equal' / 'ic' / 'icir' (estimated
  walk-forward from strictly earlier, embargoed ICs) / an explicit static
  table (--weights '{"<expr>": w, ...}', covering every expr exactly);
- the composite at a cell is the weighted mean of the factors AVAILABLE
  there, renormalised by the available |w| — a factor missing at that cell
  neither drags the score toward zero nor borrows another factor's weight;
- sign is preserved: a persistently negative-IC factor earns a negative
  weight instead of being silently flipped;
- rows before the first estimable weight stay undefined (honest empty);
- composite IC is walk-forward 70/30 like the single-factor workshop;
  factor_ic / correlation / weight turnover are in-sample diagnostics;
- the composite feeds a quantile layered backtest and (optionally)
  TopN/BottomN picks recorded at rebalance dates.

Usage:
  python3 scripts/combine.py --expr "ts_delta(close,5)/ts_mean(volume,20)" \
      --expr "-ts_delta(close,20)/close" --symbols sh600519,... --method ic \
      --rebalance 20 --horizon 5 --top-n 2
"""
import argparse, json, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import factor as F
import market_data as md

MIN_FACTORS = 2


def load_groups(spec):
    if not spec:
        return None
    return json.loads(spec if spec.strip().startswith("{") else open(spec).read())


def load_weights(spec, exprs):
    """Static weight table: JSON object covering every expr exactly."""
    w = json.loads(spec if spec.strip().startswith("{") else open(spec).read())
    missing = [e for e in exprs if e not in w]
    unknown = [e for e in w if e not in exprs]
    if missing or unknown:
        raise ValueError(f"--weights must cover every --expr exactly; missing={missing}, unknown={unknown}")
    vals = [float(v) for v in w.values()]
    if not any(vals):
        raise ValueError("at least one weight must be nonzero")
    total = sum(abs(v) for v in vals)
    return {e: float(w[e]) / total for e in exprs}


def _timeline(zs_list):
    """Sorted union of dates across factors; a date valid for any factor composites."""
    dates = set()
    for zs in zs_list:
        for series in zs.values():
            dates.update(series)
    return sorted(dates)


def _position_of(ic_rows, date_index):
    """Map each IC row's date to its position on the timeline (-1 if off it)."""
    return [(date_index.get(r["date"], -1), r) for r in ic_rows]


def _walk_forward_weights(ic_by_expr, timeline, *, method, horizon, window,
                          min_periods, rebalance):
    """Estimate weights at every rebalance position from strictly earlier,
    EMBARGOED ICs; hold forward between rebalances. embargo = one IC sample
    (≈ h sessions) when horizon > 1: the IC dated d only fully settles h
    sessions later, near the NEXT sampled date."""
    date_index = {d: p for p, d in enumerate(timeline)}
    embargo = 0 if horizon == 1 else 1
    pos_ic = {e: _position_of(rows, date_index) for e, rows in ic_by_expr.items()}
    weights = {}   # position -> {expr: w} at rebalance anchors
    for p in range(0, len(timeline), rebalance):
        estimates = {}
        for expr, pairs in pos_ic.items():
            hist = [r["ic"] for q, r in pairs if 0 <= q <= p - 1 - embargo]
            if window:
                hist = hist[-window:]
            if len(hist) < min_periods:
                continue
            mu = sum(hist) / len(hist)
            if method == "ic":
                val = mu
            else:  # icir
                if len(hist) < 2:
                    continue
                sd = math.sqrt(sum((x - mu) ** 2 for x in hist) / (len(hist) - 1))
                if sd <= 0:
                    continue
                val = mu / sd
            if math.isfinite(val):
                estimates[expr] = val
        if estimates:
            total = sum(abs(v) for v in estimates.values())
            weights[p] = {e: v / total for e, v in estimates.items()}
    return weights


def _weights_at(weights, p):
    """The weight row in force at timeline position p (held forward from the
    last rebalance anchor with estimates; None before the first one)."""
    live = None
    for anchor in sorted(weights):
        if anchor <= p:
            live = weights[anchor]
        else:
            break
    return live


def run_combine(exprs, symbols, horizon, *, method="equal", weights_table=None,
                window=None, rebalance=20, min_periods=20, groups=None,
                n_groups=5, top_n=None, bottom_n=None):
    if len(exprs) < MIN_FACTORS:
        return {"schema": "factor-combine/1", "exprs": list(exprs), "symbols": symbols,
                "verdict": {"unavailable": f"combine needs ≥{MIN_FACTORS} --expr (got {len(exprs)})"}}
    frames, metas = F.build_frame(symbols)
    zs_list = [F.factor_series(frames, F.parse(e), groups)[0] for e in exprs]
    zs_by_expr = dict(zip(exprs, zs_list))
    timeline = _timeline(zs_list)
    ic_by_expr = {e: F.ic_series(frames, z, horizon) for e, z in zip(exprs, zs_list)}

    # weight table: equal / explicit static / walk-forward ic·icir
    if method == "equal":
        table = {e: 1.0 / len(exprs) for e in exprs}
        anchors = {}
    elif method == "explicit":
        table = weights_table
        anchors = {}
    else:  # ic / icir
        table = None
        anchors = _walk_forward_weights(ic_by_expr, timeline, method=method, horizon=horizon,
                                        window=window, min_periods=min_periods, rebalance=rebalance)

    # composite: weighted mean of available factors, renormalised by available |w|
    comp = {s: {} for s in symbols}
    rows_without_weights = 0
    for p, date in enumerate(timeline):
        wrow = table if table is not None else _weights_at(anchors, p)
        if not wrow:
            rows_without_weights += 1
            continue
        for s in symbols:
            v = _blend_cell(zs_by_expr, wrow, s, date)
            if v is not None:
                comp[s][date] = v

    # diagnostics (in-sample)
    factor_ic = {e: F.ic_stats(ic_by_expr[e]) for e in exprs}
    corr = _mean_correlation(zs_list, exprs, timeline)
    turnover = _weight_turnover(anchors, table)
    ics = F.ic_series(frames, comp, horizon)
    result = {"schema": "factor-combine/1", "exprs": list(exprs), "symbols": symbols,
              "horizon": horizon, "method": method,
              "forward_return_sampling": "daily" if horizon == 1 else "non_overlapping",
              "group_z": bool(groups), "rebalance": rebalance, "window": window,
              "min_periods": min_periods,
              "embargo": "one IC sample (≈ h sessions)" if horizon > 1 else "none (h=1)",
              "cross_sections": len(ics),
              "rows_without_weights": rows_without_weights,
              "weights": ({f"static": table} if table is not None
                          else {str(p): w for p, w in sorted(anchors.items())}),
              "factor_ic": factor_ic, "factor_correlation": corr,
              "weight_turnover": turnover,
              "sources": {s: {"source": m["source"], "bars": m["bars"], "date_range": m["date_range"]}
                          for s, m in metas.items()}}
    if len(ics) < F.MIN_DATES:
        result["verdict"] = {"unavailable": f"only {len(ics)} composite cross-sections "
                                            f"(need ≥{F.MIN_DATES}) — more history or factors required"}
        return result
    split = int(len(ics) * 0.7)
    result["in_sample"] = F.ic_stats(ics[:split])
    result["out_of_sample"] = F.ic_stats(ics[split:])
    result["quantile_backtest"] = F.quantile_nav(frames, comp, n_groups)
    if top_n or bottom_n:
        result["positions"] = _positions(comp, timeline, top_n, bottom_n, rebalance)
    return result


def _mean_correlation(zs_list, exprs, timeline):
    """Mean per-date Spearman correlation between factor z vectors (≥3 shared
    symbols); None entries in the matrix mean 'never co-observed enough'."""
    n = len(exprs)
    total = [[0.0] * n for _ in range(n)]
    seen = [[0] * n for _ in range(n)]
    for date in timeline:
        for i in range(n):
            for j in range(i + 1, n):   # diagonal self-correlation carries no information
                xs, ys = [], []
                for s in zs_list[i]:
                    a = zs_list[i][s].get(date)
                    b = zs_list[j][s].get(date) if s in zs_list[j] else None
                    if a is not None and b is not None:
                        xs.append(a)
                        ys.append(b)
                if len(xs) >= 3:
                    r = F.pearson(F._ranks(xs), F._ranks(ys))
                    if r is not None:
                        total[i][j] += r
                        seen[i][j] += 1
    out = {}
    for i in range(n):
        for j in range(i, n):
            if seen[i][j]:
                v = total[i][j] / seen[i][j]
                out[f"{exprs[i]} × {exprs[j]}"] = round(v, 3)
    return out


def _weight_turnover(anchors, table):
    """Mean Σ|Δw| across consecutive weight anchors (None when static/equal
    or fewer than two anchors — turnover is a walk-forward concept)."""
    if table is not None:
        return None
    keys = sorted(anchors)
    if len(keys) < 2:
        return None
    changes = []
    for a, b in zip(keys, keys[1:]):
        wa, wb = anchors[a], anchors[b]
        changes.append(sum(abs(wb.get(e, 0.0) - wa.get(e, 0.0)) for e in set(wa) | set(wb)))
    return round(sum(changes) / len(changes), 4)


def _blend_cell(zs_by_expr, wrow, sym, date):
    """Weighted mean of the factors AVAILABLE at one (symbol, date) cell,
    renormalised by the available |w| — a factor missing there neither drags
    the score toward zero nor borrows another's weight. None when nothing is
    available or no weight is in force."""
    num = den = 0.0
    seen = False
    for e, w in wrow.items():
        v = zs_by_expr.get(e, {}).get(sym, {}).get(date)
        if v is None or w is None:
            continue
        num += w * v
        den += abs(w)
        seen = True
    return (num / den) if (seen and den > 0) else None


def _positions(comp, timeline, top_n, bottom_n, rebalance):
    """TopN/BottomN picks at rebalance dates: {+1 long / −1 short} on the
    composite rank; a symbol needs a value that date. Degenerate overlaps
    prefer the long side."""
    picks = []
    for p in range(0, len(timeline), rebalance):
        date = timeline[p]
        vals = [(s, comp[s].get(date)) for s in comp if comp[s].get(date) is not None]
        if not vals:
            continue
        vals.sort(key=lambda sv: sv[1])
        row = {"date": date, "longs": [], "shorts": []}
        if bottom_n:
            row["shorts"] = [s for s, _ in vals[:bottom_n]]
        if top_n:
            row["longs"] = [s for s, _ in vals[-top_n:]]
        if top_n and bottom_n:
            row["longs"] = [s for s in row["longs"] if s not in row["shorts"]] or row["longs"]
        picks.append(row)
    return {"rebalance": rebalance, "picks": picks,
            "latest": picks[-1] if picks else None}


def render(result):
    if "verdict" in result:
        print(f"# combine: {len(result['exprs'])} expressions")
        print(f"verdict: UNAVAILABLE — {result['verdict']['unavailable']}")
        return
    print(f"# combine: {len(result['exprs'])} factors · method {result['method']} · "
          f"horizon {result['horizon']}d · {result['forward_return_sampling']} sampling"
          + (" · within-group z" if result.get("group_z") else ""))
    for e, st in result["factor_ic"].items():
        if "unavailable" in st:
            print(f"  factor {e[:48]:<48} unavailable")
            continue
        icir = f"{st['icir']:+.2f}" if isinstance(st.get("icir"), float) else "n/a"
        print(f"  factor {e[:48]:<48} n={st['n_dates']:<4} mean IC {st['mean_ic']:+.4f} · ICIR {icir}")
    for pair, r in (result.get("factor_correlation") or {}).items():
        print(f"  corr {pair[:70]}: {r:+.2f}")
    wt = result.get("weight_turnover")
    print(f"  weights: {'static table' if isinstance(result['weights'], dict) and 'static' in result['weights'] else str(len(result['weights'])) + ' walk-forward anchors'}"
          + (f" · turnover {wt}" if wt is not None else "")
          + f" · {result['rows_without_weights']} rows before first weight")
    for label, key in (("composite in-sample (train)", "in_sample"),
                       ("composite out-of-sample (test)", "out_of_sample")):
        st = result[key]
        if "unavailable" in st:
            print(f"{label}: unavailable — {st['unavailable']}")
            continue
        icir = f"{st['icir']:+.2f}" if isinstance(st.get("icir"), float) else "n/a"
        tstat = f"{st['t_stat']:+.2f}" if isinstance(st.get("t_stat"), float) else "n/a"
        print(f"{label}: {st['window'][0]} → {st['window'][1]} · n={st['n_dates']} · "
              f"mean IC {st['mean_ic']:+.4f} · ICIR {icir} · t {tstat} · pos {st['pos_rate']:.0%}")
    qb = result.get("quantile_backtest")
    if qb:
        navs = " · ".join(f"{k} {v:.3f}" for k, v in qb["final_nav"].items())
        print(f"quantile NAV ({qb['dates_used']} dates, in-sample): {navs} · L/S spread {qb['long_short_spread']:+.3f}")
    pos = result.get("positions")
    if pos and pos.get("latest"):
        lt = pos["latest"]
        print(f"latest picks ({lt['date']}, every {pos['rebalance']} rows): "
              f"long {' '.join(lt['longs']) or '—'} · short {' '.join(lt['shorts']) or '—'}")
    print("· composite = weighted mean of available factors, renormalised · weights never see "
          "their own forward window (embargo) · zero LLM calls · not investment advice")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dsh-vibe-trading combine")
    ap.add_argument("--expr", required=True, action="append", help="factor expression (≥2)")
    ap.add_argument("--symbols", required=True, help="comma-separated, ≥5 for a real cross-section")
    ap.add_argument("--method", choices=("equal", "ic", "icir", "explicit"), default="equal")
    ap.add_argument("--weights", metavar="JSON", help="static {expr: w} table (method=explicit)")
    ap.add_argument("--horizon", type=int, default=5)
    ap.add_argument("--window", type=int, default=None, help="trailing ICs per weight estimate")
    ap.add_argument("--rebalance", type=int, default=20, help="re-estimate weights every N rows")
    ap.add_argument("--min-periods", type=int, default=20)
    ap.add_argument("--groups", metavar="JSON", help="symbol→label map for within-group z")
    ap.add_argument("--n-groups", type=int, default=5, help="quantile layered backtest groups")
    ap.add_argument("--top-n", type=int, default=None, help="record TopN long picks at rebalance dates")
    ap.add_argument("--bottom-n", type=int, default=None, help="record BottomN short picks")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    weights_table = load_weights(args.weights, args.expr) if args.method == "explicit" else None
    result = run_combine(args.expr, symbols, args.horizon, method=args.method,
                         weights_table=weights_table, window=args.window,
                         rebalance=args.rebalance, min_periods=args.min_periods,
                         groups=load_groups(args.groups), n_groups=args.n_groups,
                         top_n=args.top_n, bottom_n=args.bottom_n)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    else:
        render(result)


if __name__ == "__main__":
    main()
