# ROADMAP — dsh-vibe-trading

North star: the third block of the three-repo family, same playbook as
[dsh-TradingAgents](https://github.com/vicfei/dsh-TradingAgents) /
[dsh-ai-hedge-fund](https://github.com/vicfei/dsh-ai-hedge-fund):
**100–300★ in 30 days**, riding the HKUDS/Vibe-Trading (38.5k★) search gravity.

## Positioning discipline (this repo's own)

Upstream Vibe-Trading is itself an MCP server — **the plugin must win on deep
integration**: orchestrated research loop, deterministic compute layer (numbers
from code), interactive cards, auditable trail. Any release that degenerates
into "MCP call wrapper" forfeits its reason to exist (the README table says so).

**Competitive read (2026-11-19 deep-dive, issue #1)**: the incumbent is not
just big — its honesty engineering (grounding registry, versioned research
artifacts, unavailable-not-zero, out-of-sample discipline, source-metadata
disclosure) is converging on our soul. Response: **win the governance depth
lane, never the breadth lane**. Explicitly renounced: broker connectors,
desktop app, IM channels, 19-broker matrices. Four clean-room idea adoptions
(ideas, not code — upstream is MIT but family discipline is net-room):
versioned artifacts + revision diff, unavailable ≠ 0 ≠ empty-set semantics,
train→freeze→holdout OOS discipline, data-source metadata riding with every
dataset.

## Star strategy (shared with the other two repos)

1. Name = traffic: keep `Vibe-Trading` full name; npm `dsh-vibe-trading` locked (0.0.1 live).
2. Keyword matrix: vibe-trading, deepseek-harness, dsh, quant-research, factor,
   interactive-charts, technical-analysis, ic-memo, research-trail.
3. Hook: the **6-second real-data demo** ("question in, research pack out") —
   the SVG card is post-ready; the revision-diff demo (V2) becomes hook #2.
4. Channels: three-repo same-day combo, cross-links; this repo's asset =
   interactive-card screenshot vs a raw-MCP conversation.
5. awesome-dsh submission after npm 0.1.0 (family queue: #16227 / #16447 / #16751 precedent).

## Milestones

### M0 · Engine smoke ✅ (2026-11-16)
LLM plans → deterministic layer (K-lines / stats / SMA-cross backtest /
inline SVG) → LLM interprets with [F#] field citations and small-sample
self-exposure. Real data 6s per run (茅台 vs 上证), trail HTML+JSON on disk.

### V1 · Release train + engine hardening ✅ (2026-11-19)
- [x] V1.1 EN-first: engine output English default + `--lang zh` fallback;
      README pure EN + `README.zh-CN.md` translation (international-first rule)
- [x] V1.2 honest-unavailable semantics: every stat/backtest field is
      `{value | unavailable + reason}` (insufficient sample / missing data /
      non-finite) — never 0, never silently dropped; trail records the reasons
- [x] V1.3 source metadata rides: each dataset carries
      {source, symbols, date_range, adjustment, fetched_at, coverage gaps},
      rendered on card + trail (the "calibers ride" DNA, data edition —
      cross-links the dsh-WrenAI discipline)
- [x] V1.4 out-of-sample discipline: mini backtest splits train/holdout —
      parameters selected on train only, frozen, holdout reported separately
      with an explicit in-sample vs out-of-sample line
- [x] V1.5 release train scaffolding: root package + bin shim + dsh.bundle +
      skill + hermetic tests + CI (the dsh-WrenAI kit pattern); owner publish;
      awesome-dsh submission

### V2 · Versioned research artifacts ✅ (2026-11-19, the counter-moat)
- [x] trail promoted to first-class artifact: named, dated; question + evidence
      fields + conclusion + source metadata; `vibe save / list / show / diff /
      export` (JSON + Markdown)
- [x] revisions: re-ask with new evidence → new revision, any two revisions
      diffable (content, evidence, conclusion) — "research that outlives the
      chat, in open files you own"
- [x] artifact listing across trails (question / symbol / date)

### V3 · Workbench ✅ (2026-11-19 → npm 0.3.0)
- [x] cross-sectional screener: multi-symbol momentum / volatility / volume
      anomaly boards (deterministic ranking, same [F#] citation discipline)
- [x] indicator library: MACD / RSI / correlation matrix (+ northbound flow if
      reachable key-free)
- [x] multi-question session: continuous follow-ups, one accumulating trail
- [x] typed DSH host tools (vibe_research / vibe_scan, host-shape verified); full Web-canvas rendering moves to V5

### V4 · Factor workshop (0.4.x)
- [x] factor DSL: expression → deterministic compute; quick IC backtest with
      walk-forward (OOS discipline inherited from V1.4) — ast-whitelist
      evaluator (no eval), ts_* rolling ops, per-date cross-sectional z-score,
      Spearman rank IC, 70/30 train/test reported side by side, never blended;
      <5-symbol cross-sections skipped and counted, <20 dates → honest
      unavailable. Live first run (2026-12-14, CN pool): in-sample IC +0.085
      (t 2.42) vs out-of-sample −0.007 — the OOS line catching exactly what
      it exists to catch.
- [x] family interop (TradingAgents half): `vibe committee <trail> --ticker`
      hands a trail to the committee as its evidence card (from_trail.py
      auto-detection); `scan/factor --watchlist` screens the family pool file
- [ ] family interop (ai-hedge-fund half): persona valuation consumes the
      same trail
- [x] stage 0 caliber fixes (0.5.0): non-overlapping end-anchored h-day
      forward-return sampling (0.4.0 first run train t 2.33 → 0.70 under the
      fix — the √h overlap inflation said out loud); `--groups` within-group
      z (unlabeled and degenerate groups stay NaN, no global fallback);
      single-factor quantile layered NAV attached
- [x] stage 1 multi-factor proper (0.5.0): `combine` under a weight-table
      contract (equal / walk-forward ic·icir with a horizon embargo the
      upstream reference lacks / explicit static table), per-cell
      renormalisation over available factors, sign preserved; composite 70/30
      IC + quantile backtest + TopN/BottomN picks; batch `--expr` scan with
      E[max]-under-null deflation (live N=4: best +0.14 vs E[max] +0.25,
      survives: no). Distilled from the HKUDS/Vibe-Trading deep-dive
      (4104d5a9); zoo vendoring (route A stage 2) deliberately deferred

### V5 · Ecosystem (0.5.x)
- [ ] RESEARCH-TRAIL spec (IC-MEMO's sister file): format versioned, stdlib
      validator, CI enforcement — third family interchange format
- [ ] searchable question history as an asset — persisted into a WeKnora
      knowledge base via the family bridge pattern (zero bespoke storage)
- [ ] monthly incumbent digest: track upstream releases, documented idea
      intake (compete with a notebook, not vibes)

## Discipline (non-negotiable)

- Numbers come only from the deterministic layer; findings cite [F#] fields;
  insufficient samples must self-expose; unavailable is never rendered as 0.
- No advice (interpret structure, don't call direction); SVG cards stay
  zero-dependency (no CDN).
- Trails are append-only — revisions add, never rewrite.
