## 0.5.0 (2026-12-16) — multi-factor proper + caliber fixes (route A stages 0+1)

Distilled from the HKUDS/Vibe-Trading upstream deep-dive (pinned 4104d5a9);
the zoo vendoring (route A stage 2) is deliberately deferred.

- **Stage 0 — the workshop stops flattering itself (#29/#30)**: forward-return
  IC at horizon h>1 now samples **non-overlapping, end-anchored** — overlapping
  h-day windows share h-1 sessions and inflate the naive t by ~√h. The 0.4.0
  first run's train t 2.33 becomes **0.70** under the fix (296 → 60
  cross-sections), disclosed in README. `--groups <json>` z-scores
  within label groups (unlabeled / lone / zero-spread groups stay NaN — no
  global fallback). Single-factor runs attach an in-sample quantile layered
  NAV (Group_1..N equal-weight, next-day close, L/S spread).
- **Stage 1 — the multi-factor proper**: new `combine` subcommand under a
  **weight-table contract** (equal / walk-forward ic·icir / explicit static
  table covering every expr exactly). Weights at row p are estimated only
  from strictly earlier ICs **with a one-sample (≈h-session) embargo** the
  upstream reference lacks — an IC dated d consumes forward returns through
  ~d+h and must not price a weight dated before that. Per-cell
  renormalisation over the factors available at each cell (a missing factor
  neither drags the composite to zero nor borrows another's weight); sign
  preserved (a reversed factor earns a negative weight); rows before the
  first estimable weight stay honestly empty. The composite gets its own
  70/30 IC split, factor_ic/correlation/turnover diagnostics, quantile
  layered backtest and TopN/BottomN picks at rebalance dates
  (artifact-saveable). Note: leading-minus expressions need the
  `--expr=-…` form.
- **Batch scan with multiple-testing deflation**: repeated `--expr` on
  `factor` screens N candidates on one shared panel and deflates the best
  ICIR against the expected max under a null (σ·√(2 ln N), first-order) with
  a deflated PSR (Bailey–López de Prado conventions: per-observation
  statistic, non-excess kurtosis). Live N=4: best +0.14 vs E[max] +0.25 →
  survives: no — the honesty working.
- Tests 60 → **85** hermetic checks (non-overlap counts, group-z NaN policy,
  embargo boundary, sign preservation, per-cell renorm, quantile
  monotonicity, pick disjointness, E[max]/PSR units, engine dispatch); live
  E2E green on the CN pool (single / scan / combine).

## 0.4.0 (2026-12-14) — US channel ladder + one-key family bridge + factor workshop

V4 lands, plus the two P0/P1 items from the 2026-12-14 plan.

- **US K-line channel ladder (#25)**: `us*` symbols no longer die on the tencent boundary-bar degradation — tencent-ifzq → sina US daily K → eastmoney push2his (105/106/107 prefix probing), the family's 2026-11-24 outage-rebuild recipes. The serving channel rides in `source` metadata; failed channels ride as `channel_failures`, never silent. Live: NVDA/AAPL served by sina, 320 bars full OHLCV.
- **One-key family bridge (#26)**: `vibe committee <trail|name> --ticker X` sends a saved trail to the dsh-TradingAgents committee as its evidence card (findings ride as a conspicuously-marked *PRIOR LLM INTERPRETATION* research note). Live E2E: run → trail → committee 32s/6 calls, memo carries `[A28]-[A30] research_note`. `scan --watchlist <json>` screens the family pool file with honest sh/sz/bj mapping (bj refused honestly, dotted US tickers accepted).
- **Factor workshop (#27, the V4 main course)**: `vibe factor --expr "ts_delta(close,5)/ts_mean(volume,20)" --symbols …` — a safe expression DSL (ast whitelist, **no eval**; eager validation refuses attribute access/subscripts/lambdas/unknown names at parse time), ts_* rolling ops with None warmup propagation, per-date cross-sectional z-scores, **Spearman rank IC vs forward returns with walk-forward 70/30 train/test reported side by side**. Honest-unavailable below 5 symbols / 20 cross-sections; per-symbol source metadata rides; `--watchlist` unions the family pool; `--name` saves a versioned artifact; zero LLM calls. Live first run: in-sample IC +0.085 (t 2.42) vs out-of-sample −0.007 — the OOS line catching exactly what it exists to catch.
- Also: dsh 0.3.0-rc.1 compatibility (skill wiring, 0.3.1 #23); test suite 35 → 60 hermetic checks.

## 0.3.1 (2026-12-14) — dsh 0.3.0-rc.1 compatibility

- **Skill wiring (#22/#23)**: dsh-skill-filesystem only scans project/user roots — it never walks installed bundle packages, so the packaged SKILL.md shipped but never appeared in any skill listing. The bundle patch now wires `customSkillDirs` (official dsh-sdk-app idiom, same fix as dsh-TradingAgents #65), resolved by package name (the patch JS sandbox `baseUrl` points at the profile, not the package). Live-verified on @deepseek-ai/dsh 0.3.0-rc.1 with a seven-surface matrix: version gate (zero warnings), composition, tool registration (`vibe_research` + `vibe_scan`), deterministic `vibe_scan` E2E (real Tencent board, 0s, zero LLM), `vibe_research` LLM-loop E2E (cited computed fields, honest-gaps section intact), CLI, boot.

# Changelog

## 0.3.0 (2026-11-19) — first real release: workbench complete

The V1–V3 line ships as one release (0.1.0/0.2.0 were internal development
versions, never published; the registry jumps 0.0.1 → 0.3.0).

### Engine hardening (V1)
- English-first output with `--lang zh` fallback (family rule); the
  interpreter states which parts of the question the results do NOT answer.
- **Honest-unavailable semantics**: every computed field is a number or
  `{"unavailable": reason}` — never a fake 0; win rate requires ≥10 trades.
- **Source metadata rides** with every dataset (source / adjustment /
  date-range / bars / coverage gaps >10d) — terminal brief, SVG card, trail.
- **Out-of-sample discipline**: SMA20/60 mini backtest splits trades by exit
  date into train/holdout (70/30) with frozen a-priori parameters.
- Rigor-pass bug fix: M0's `sum(1+r)-1` compounding artifact (+283.8%
  displayed where the true compounded return was −15.6%) → `math.prod(1+r)-1`.
- US history degraded upstream (tencent endpoint returns boundary bars only);
  degenerate series are refused honestly instead of computed on.

### Versioned research artifacts (V2)
- Named append-only artifacts: `--name` appends rN+1 and never rewrites;
  `artifacts list|show|diff|export`; deterministic field-level diff (numeric
  deltas, unavailable↔available transitions, findings similarity);
  self-contained markdown export.

### Workbench (V3)
- `scan` boards: momentum / volatility / volume rankings + 60d
  correlation-matrix board — zero LLM calls, unavailable ranks last.
- Indicator library: MACD(12,26,9), Wilder RSI(14), pairwise correlation.
- `chat` sessions: one data fetch, many questions (follow-ups interpret on
  the cached computed layer, one LLM call each); `/data /refresh /save /quit`;
  sessions replay via `artifacts show`.
- Typed DSH host tools (`vibe_research`, `vibe_scan`) via
  @deepseek-ai/dsh-tools — verified on the real host shape.

### Packaging
- npm package with bin shim + DSH bundle manifest + skill; hermetic test
  suite (35 checks) + CI (tests, shim, syntax, publish dry-run).

## 0.0.1 (2026-11-17)
Name-reserving placeholder.
