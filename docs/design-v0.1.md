---
title: StayFrosty v0.1 detailed design
version: 0.1-draft
status: design draft
date: 2026-12-26
repository: github.com/gopalchand/StayFrosty
licence: MIT
audience: humans and AI coding agents
---

# StayFrosty v0.1 detailed design

![StayFrosty control system view](images/stayfrosty-control-system.png)

StayFrosty is a local-first, advisory-only system. It analyses PC sensor logs and process load, separates sustained heating from transient spikes, and proposes change-controlled fan-curve updates that balance protection against noise. frosty coordinates: it notices inefficiency and asks for options. ice holds the knowledge of the fan software and is deterministic. The [README](../README.md) gives the overview, security requirements, dependencies and licences. Design decisions are logged in [decisions.md](decisions.md).

## 0. How to read this document

- Requirement IDs are stable: `AC-` acceptance criteria, `Z-` zone rules, `C-` components, `M-` metrics, `T-` MCP tools, `SEC-` security, `OD-` open decisions. Refer to them by ID.
- MUST, SHOULD and MAY follow RFC 2119 meaning.
- Values written as `<...>` are placeholders. Thresholds must come from component specifications and your own logs. This document sets no safe temperature or duty value.
- Paths are relative to the repository root unless stated.
- Facts about external tools (HWiNFO64, LM Studio and others) are in the README Licences section.

## 1. Purpose and scope

v0.1 analyses HWiNFO64 CSV logs and process load on one Windows PC. It computes metrics that tell sustained heating from brief spikes, backtests candidate fan curves, and produces options that a human reviews and applies. Nothing in v0.1 writes to the fan software.

### In scope

- Ingest HWiNFO64 CSV into typed Parquet (bronze, silver, gold).
- Collect process and resource load into a private store and sanitise it into a public store.
- Metrics: filtered temperature, sustained-breach events, trend projection, degree-hours.
- `ice`: a deterministic service with a neutral curve schema, validation, translation to the fan software JSON, option search, staging and a diff, exposed to frosty over MCP at intent level.
- A read-only MCP server with named tools, and the `frosty` coordinator that asks ice for options and ranks them.
- A backtest, run inside ice, that scores a candidate on protection and noise.

### Out of scope

- Writing to the fan software, BIOS or firmware.
- A model inside ice (decision D-004).
- Network services, multi-user use, cloud deployment, model fine-tuning (see section 14).
- Thermal cycle counting (rainflow), deferred until after M2.

### Acceptance criteria

| ID | Criterion |
|---|---|
| AC-1 | A 5 second spike in synthetic data produces no sustained-breach event. A 10 minute ramp produces one. |
| AC-2 | Every option passes schema and bounds validation, or is rejected with a reason. |
| AC-3 | The agent can read data only through the named MCP tools and cannot reach private data. |
| AC-4 | Rerunning bronze to gold on the same input yields identical gold tables. |
| AC-5 | frosty never receives curve points, config JSON, identifiers or free text from the fan config. |
| AC-6 | The same inputs to `request_options` yield the same options in the same order. |

## 2. Glossary

| Term | Meaning |
|---|---|
| slate | Sensor time series from HWiNFO64 and the metrics built from them |
| chalk | Process and resource load, in a private raw store and a public sanitised store |
| ice | The deterministic service between frosty and the fan software: knows the config format, drafts options by search, validates, stages and diffs. Exposed to frosty over MCP at intent level |
| frosty | The advisory AI coordinator. The only AI component. Notices inefficiency, asks ice for options, ranks them |
| policy | Markdown and YAML files holding thresholds, noise rules and hard bounds |
| bronze, silver, gold | Raw, cleaned and summarised data stages, stored as Parquet |
| plant, actuator | In the control view: the PC, and the fans |

## 3. Trust zones

![StayFrosty trust zones view](images/stayfrosty-trust-zones.png)

There are three zones. Data crosses a boundary only at the points named below.

| Zone | Contents | Who may read it |
|---|---|---|
| Private | HWiNFO64 CSV, bronze data, `collect_chalk.py`, raw chalk, the real fan config | Only `ingest_clean.py`, `sanitise_chalk.py`, ice and the user |
| Public (local, read-only to frosty) | Silver and gold data, public chalk, policy files, MCP server, frosty | frosty, through MCP tools only |
| Change control | ice, staged options, your approval, the fan software | The user. frosty can call ice's tools and cannot write here |

| ID | Rule |
|---|---|
| Z-1 | The HWiNFO64 CSV is private. It may contain machine-identifying labels. Raw logs and bronze data stay in the private zone. |
| Z-2 | `ingest_clean.py` is the only crossing for sensor data. It maps columns through an allowlist in `config/sensors.yaml` and drops every unmapped column. |
| Z-3 | `sanitise_chalk.py` is the only crossing for process data. It maps each process to a category from a closed list and outputs only the category and one-minute buckets. It drops process names, titles, command lines and paths (decision D-001). |
| Z-4 | Nothing in the public zone has a path, credential or connection to the private zone. |
| Z-5 | frosty has no write access to the change-control zone. It may call ice's intent-level tools. ice stages options for review and never applies them (decision D-004). |
| Z-6 | ice is the only crossing for fan config data. Its outputs carry only neutral labels from a closed list (such as gpu or nvme) and numbers. It drops identifiers, nicknames, curve points and other free text. frosty's inputs to ice use a closed vocabulary with validated parameters. |

## 4. Component and file map

All code lives in the `stayfrosty` package under `src/` (decisions D-002 and D-004).

| ID | File | Location | Zone | Reads | Writes |
|---|---|---|---|---|---|
| C-1 | `ingest_clean.py` | `src/stayfrosty/slate/` | Private to public | HWiNFO CSV, `config/sensors.yaml` | bronze (private), silver (public) |
| C-2 | `build_slate_gold.py` | `src/stayfrosty/slate/` | Public | silver, protection parameters (from `policy/slate_protect.md` once its loader exists) | slate gold |
| C-3 | `collect_chalk.py` | `src/stayfrosty/chalk/` | Private | live process data (`psutil`, GPU tools) | raw chalk |
| C-4 | `sanitise_chalk.py` | `src/stayfrosty/chalk/` | Private to public | raw chalk, category allowlist (outside git) | public chalk silver |
| C-5 | `build_chalk_gold.py` | `src/stayfrosty/chalk/` | Public | public chalk silver | chalk gold |
| C-6 | `mcp_server.py` | `src/stayfrosty/mcp/` | Public | slate gold, chalk gold, `policy/`, and ice's tools | nothing (read-only; ice stages options) |
| C-7 | `backtest.py` | `src/stayfrosty/backtest/` | Public | gold data, candidate curve (called by ice, not by frosty) | scores |
| C-8 | frosty coordinator | `src/stayfrosty/frosty/` | Public | MCP tools only | a request and a ranking |
| C-9 | ice | `src/stayfrosty/ice/` | Change control | intent, `policy/bounds.yaml`, the private fan config, backtest scores | staged options, validated curve, fan software JSON, diff |
| C-10 | policy | `policy/` | Public, read-only to frosty | | |
| C-11 | config | `config/` | | | |
| C-12 | `metrics.py` | `src/stayfrosty/slate/` | Public | plain sequences passed in by `build_slate_gold.py` | nothing (pure functions, decision D-005) |

![StayFrosty code and files view](images/stayfrosty-code-and-files.png)

## 5. Data design

All data is Parquet. Polars does ingest and cleaning, and writes the gold tables using the plain-Python maths in `metrics.py` (decision D-005). DuckDB is the read-only query engine behind the MCP tools (M5). Timestamps are UTC. Canonical column names come from `config/sensors.yaml`.

| Layer | Table | Zone | Key columns | Notes |
|---|---|---|---|---|
| bronze | `hwinfo_raw` | Private | file_id, row_n, ingest_ts, raw columns as text | Exactly as received. Never edited. |
| silver | `sensors` | Public | ts_utc, canonical sensor columns (typed) | Allowlisted columns only. Gaps flagged. |
| silver | `fan_state` | Public | ts_utc, fan_id, duty_pct, rpm, ice_version | Separates load effects from earlier curve changes. |
| gold | `minute_stats` | Public | ts_minute, sensor, mean, min, max, p95 | 1 second and 15 minute grains later. |
| gold | `breach_events` | Public | sensor, start, end, duration_s, peak, peak_filtered, degree_hours | One row per sustained-breach event. `peak` is the raw peak. |
| gold | `degree_hours_daily` | Public | date, sensor, degree_hours | |
| private | `chalk_raw` | Private | ts, process, cpu, gpu, mem, disk, net | Never exposed. |
| silver | `chalk_public` | Public | ts_minute, category, cpu_pct, gpu_pct, mem_mb, net | Output of the sanitiser. Categories only. |
| gold | `chalk_minute` | Public | ts_minute, category, cpu_pct, gpu_pct, mem_mb | Per-category load. |

## 6. Metrics

All parameters come from `policy/slate_protect.md` and `policy/silent_night.md`. These definitions are design proposals.

| ID | Metric | Definition |
|---|---|---|
| M-1 | Filtered temperature | `Tf[k] = Tf[k-1] + a * (T[k] - Tf[k-1])`, with `a = 1 - exp(-dt / tau)`. `tau` is near the heatsink time constant, fitted from data. |
| M-2 | Sustained breach | An event starts at the first sample where `Tf` is above the threshold. It ends when `Tf` falls below the threshold minus `hysteresis_c`, or at a gap in the log. It counts only if it lasts at least `persistence_s`. |
| M-3 | Trend and projection | Least-squares slope of `Tf` over `window_s`. Projected value is `Tf + slope * horizon_s`. |
| M-4 | Throttle override | Raw temperature within `margin_c` of the throttle point triggers an immediate ramp. The top of the ice curve MUST reach full duty. |
| M-5 | Degree-hours | Integral of `max(0, T - T_ref) dt` over the raw temperature, in degree-hours. Each sample after the first adds its excess times the time since the previous sample. Intervals that end on a gap are skipped. |
| M-6 | Thermal cycles | Rainflow count on `Tf` weighted by swing. Deferred until after M2. |
| M-7 | Noise cost | Integral of `w(t) * noise_dB(duty(t)) dt` from the fan calibration table, plus a penalty on speed-change frequency. |
| M-8 | Fan power estimate | Sum over fans of `P_rated * (rpm / rpm_max)^3`, from logged RPM and rated fan power. Fan affinity laws suggest power rises roughly with the cube of speed ([Wikipedia: Affinity laws](https://en.wikipedia.org/wiki/Affinity_laws)), but real fans deviate, so scores that use it are advisory. Rated power comes from fan specifications (OD-7). |

### Implementation status

M-1, M-2 and M-5, and the minute statistics, are implemented in `src/stayfrosty/slate/metrics.py` as plain-Python functions with no default thresholds (decision D-005). M-3 and M-4 are not implemented yet. M-6 is deferred. M-7 and M-8 belong to ice and the backtest (M4 and M5).

### Objective

ice scores each candidate option with `J = P + lambda * N`. `P` is a weighted sum of degree-hours, sustained-breach seconds and throttle events, with throttle events weighted so heavily that they dominate. `N` is the noise cost (M-7) plus a weighted fan power estimate (M-8). `lambda` and the power weight are set in `policy/silent_night.md`, and frosty cannot change them. Protection is a hard constraint, not a trade: a candidate that increases throttle events MUST be rejected whatever its `J`. frosty's goal in v0.1 is to reduce `N` while protection holds.

### Backtest model

The backtest replays logged load through a first-order thermal model: `C dT/dt = Q(load) - (T - T_ambient) / R(duty)`, with `R` falling as duty rises. This form is a starting proposal. Fit it on part of the logs and report the error on held-out logs. If the error is too large to rank options, effects MUST be marked advisory-only in what ice returns. The backtest replays raw temperatures through the fan software's Time Average windows (decision D-003).

## 7. Policy files

Policy files hold every threshold, so thresholds exist in one place. Each has YAML front matter for code and prose for people and frosty. frosty cannot edit them.

| File | Contents |
|---|---|
| `policy/slate_protect.md` | Thresholds per component, reference temperature, persistence, filter tau, trend window and horizon, throttle override, metric definitions, what counts as a protection failure |
| `policy/silent_night.md` | lambda, power weight, calibration table, quiet hours, noise ceilings, maximum speed changes per hour, when noise is acceptable |
| `policy/bounds.yaml` | Duty floor above fan start speed, maximum step per change, top-of-curve rule, allowed temperature range, monotonic requirement, lever ranges for the option search |

Illustrative structure (placeholders only):

```yaml
# policy/slate_protect.md (front matter)
components:
  cpu_package:
    reference_c: <from component spec>
    threshold_c: <from component spec>
    throttle_c: <from component spec>
persistence_s: <chosen from logs>
filter_tau_s: <fitted>
hysteresis_c: <chosen>
trend: {window_s: <chosen>, horizon_s: <chosen>}
```

```yaml
# policy/bounds.yaml
duty_floor_pct: <fan start speed plus margin>
max_step_pct: <chosen>
top_of_curve: {temp_c: <below throttle>, duty_pct: 100}
monotonic: true
```

## 8. ice

ice is code, not AI (decision D-004). frosty never sees or writes the raw fan software JSON, curve points or identifiers.

| Function | Description |
|---|---|
| Neutral schema | Curve id, source sensor, points (temperature, duty), hysteresis, response times, minimum duty, fan list, version |
| Validation | Schema check plus bounds: duty floor, maximum step, monotonic curve, top-of-curve rule, temperature range |
| Translation | One adapter per fan program converts between the neutral schema and its JSON |
| Option search | Deterministic search over the levers, within `policy/bounds.yaml`. Fixed order and seeds. Each option is scored by the backtest |
| Staging | Options are stored with a change id bound to a hash of the base config. A stale id is rejected |
| Diff | Human-readable diff of an option against the current curve, with backtest scores attached. Shown to the user, never to frosty |
| History | Neutral curves and rendered JSON are committed to git. Every applied change is a commit |
| No apply | ice never writes to the fan software. The user applies the validated output |

The first adapter targets FanControl config version 291 (decision D-003). [skills.md](../src/stayfrosty/ice/skills.md) is the format reference, with every statement tagged File, Docs, Reported or Assumed. In v0.1 the adapter may change only the points of Graph curves, hysteresis values and Time Average windows, and it copies everything else unchanged. Those three are also the levers of the option search.

`examples/fancontrol_config.example.json` is a minimal synthetic example: one control, one CPU, one GPU and one NVMe drive, and no motherboard sensor. It does not represent a full system, which has more controls, more GPUs and drives, and multi-sensor mixes. Do not infer limits or logic from it alone. Adapter tests use a larger generated fixture (section 11). Real configs hold hardware identifiers, so they and their history live in a private repository.

## 9. MCP tools and the option contract

The MCP server opens public data read-only. It exposes only these named tools. It does not expose raw SQL. Parameters are validated and result size is capped. T-8 to T-10 are backed by ice and have no apply path.

| ID | Tool | Returns |
|---|---|---|
| T-1 | `list_sensors` | Canonical sensors and units |
| T-2 | `get_thermal_summary` | Stats for a sensor and period at a chosen grain |
| T-3 | `get_breach_events` | Sustained-breach events above a minimum duration |
| T-4 | `get_degree_hours` | Degree-hours per sensor and period |
| T-5 | `get_load_by_category` | Public chalk load by category and bucket |
| T-6 | `get_fan_state` | Duty, rpm and ice version over a period |
| T-7 | `get_policy` | Policy values and prose, read-only |
| T-8 | `describe_levers` | Heat sources by neutral label, and the levers that can change for each, in plain terms with bounds |
| T-9 | `request_options` | For a closed-vocabulary intent (heat source, disturbance category, goal, numeric constraints): options with predicted protection margin, noise and fan power, advisory flags, and a change id |
| T-10 | `explain_option` | Which levers an option changes and the predicted effects, without curve points |

### Option request and proposal

frosty sends an intent and receives options. Its proposal to the user carries these fields: `intent`, `change_id`, `rationale`, `predicted_effects` (marked advisory if applicable), `evidence` (tool calls used), and `assumptions`. The user runs `ice validate <change_id>`, reviews the diff that ice shows, and loads the resulting file. Nothing is applied automatically.

### Model runtime

LM Studio is the default local runtime in M5, so derived data stays on the machine. A hosted model is optional and counts as data leaving the machine (SEC-15). LM Studio settings: local network serving off, authentication on, only the StayFrosty MCP server added.

## 10. Security requirements and how the design meets them

| ID | Requirement | Design response |
|---|---|---|
| SEC-1 | Human approval | No write path from frosty. The user applies changes. |
| SEC-2 | Validation | ice validates every option against bounds. |
| SEC-3 | Independent fallback | Full-speed fallback in the fan software or BIOS, outside this project. |
| SEC-4 | Private store isolation | Rules Z-1 to Z-4. |
| SEC-5 | No free text to the agent | Public chalk holds closed-list categories only (D-001). ice emits neutral labels only (Z-6). |
| SEC-6 | Read-only named tools | Section 9. The ice tools stage options and never apply them. |
| SEC-7 | Locked-down query engine | DuckDB read-only, external access off, config locked, public directory only. |
| SEC-8 | Secrets out of git | The real category allowlist is stored outside the repository. |
| SEC-9 | No sensitive data in git | Only synthetic fixtures. Secret scanning in CI. |
| SEC-12 | Dependency hygiene | Lockfile, pip-audit, licence scan in CI. |
| SEC-16 | ice interface | Closed-vocabulary inputs, neutral outputs, no apply tool, change ids bound to a config hash. |

SEC-10, SEC-11, SEC-13, SEC-14 and SEC-15 are described in the README.

## 11. Testing

- Fixtures: a generator produces synthetic HWiNFO-style CSVs with known spikes, ramps, gaps and renamed sensors. No real logs are committed.
- Adapter fixtures: the public example is minimal, so a generator also builds a larger synthetic FanControl config with several GPUs and NVMe drives, motherboard sensors, flat curves, hidden controls and duplicate fan sensors. No real config is committed.
- Metric tests: a 5 second spike gives no breach (AC-1). A 10 minute ramp gives one breach with the expected duration. Degree-hours match a hand calculation. The tests of the maths in `metrics.py` need no data-frame library. Test thresholds are synthetic and are not guidance for any component.
- Property tests: ice rejects any option that breaks the floor, step limit, monotonic rule or top-of-curve rule. The sanitiser only ever emits a category from the closed list.
- Intent API tests: free text or out-of-vocabulary parameters are rejected. A hostile nickname or identifier in a fan config never appears in ice output (AC-5, Z-6). The same inputs give the same options (AC-6). A stale change id is rejected.
- Zone tests: `ingest_clean.py` drops unmapped columns. A hostile process name in raw chalk does not appear in public chalk. The MCP server cannot reach private paths.
- Reproducibility: rerunning bronze to gold gives identical gold tables (AC-4).
- Baseline comparison (M5): run ice's option search on a schedule with no model, and compare it with frosty's choices on logged scenarios.
- CI: ruff, mypy, pytest, pip-audit, gitleaks, licence scan and CodeQL on every pull request. AI reviewers are advisory only.

## 12. Milestones

| Milestone | Deliverable | Done when |
|---|---|---|
| M1 Ingest | Repo CI, `ingest_clean.py`, `config/sensors.yaml` | Fixture CSV round-trips and unmapped columns are dropped. CI green. |
| M2 Gold metrics | `build_slate_gold.py`, `metrics.py` | Spike and ramp tests pass. Thresholds read from `policy/slate_protect.md`. |
| M3 Chalk | `collect_chalk.py`, `sanitise_chalk.py`, `build_chalk_gold.py` | Zone and injection tests pass. |
| M4 Backtest | `backtest.py`, thermal model fit | Held-out error reported. Ranking sanity checks pass. |
| M5 Agent | ice (option search, intent tools), `mcp_server.py`, frosty requesting and ranking options | End-to-end option staged, validated and diffed. Baseline comparison reported. |

## 13. Risks and open decisions

| ID | Item | Plan |
|---|---|---|
| OD-1 | Fan software JSON structure | Decided for the first adapter (D-003, FanControl 291). Remaining semantics are tagged Assumed in skills.md and must be confirmed before M5. |
| OD-2 | A first-order thermal model may rank options poorly | Report held-out error. Fall back to advisory-only effects. |
| OD-3 | Driver updates rename HWiNFO sensors | Mapping file and a test that flags unmapped sensors. |
| OD-4 | Whether sanitised process names may reach frosty | Decided: categories only (D-001, see decisions.md). |
| OD-5 | Separate OS account or container for the MCP server (a SHOULD) | Higher priority since D-004: the ice tools sit behind the MCP server and ice reads the private fan config. Decide at the start of M5. |
| OD-6 | Local model quality | Keep the maths in code. Evaluate before any tuning track. |
| OD-7 | Component and fan limits are not set here | Take them from vendor specifications, including rated fan power for M-8. |
| OD-8 | frosty may add nothing over a scheduled ice search (D-004 R-4) | Baseline comparison at M5. Shrink frosty's role if there is no gain. |
| OD-9 | The fan power estimate is approximate and fan power is small (D-004 R-3) | Keep the power term advisory. Treat noise as the main term. |
| OD-10 | The ice interface is a new attack and leakage surface (D-004 R-5, R-6) | Closed vocabulary, neutral outputs, leakage tests, process isolation (OD-5). |
| OD-11 | Staged options can go stale (D-004 R-8) | Bind change ids to a config hash. Reject stale ids. |
| OD-12 | Deterministic search may overfit the logged load (D-004 R-1) | Held-out evaluation, narrow lever ranges, hard bounds. |
| OD-13 | The gold build runs its sequential maths in Python (D-005) | Fine for the scaffold. Revisit if a full build on real logs takes more than a few minutes. |

## 14. Roadmap beyond v0.1

Optional tracks, each with an entry condition and a licence check: A notifications (n8n), B model tuning (Unsloth), C offline optimisation (Agent Lightning, using the backtest as reward), D cloud learning port (Fabric and Copilot Studio, on synthetic data only). None may weaken SEC-1 to SEC-9. See the README roadmap.

## 15. Images

| File in `docs/images/` | Shows |
|---|---|
| `stayfrosty-control-system.png` | Fast loop and advisory loop, with frosty asking ice for options |
| `stayfrosty-trust-zones.png` | Private, public and change-control zones (Z-1 to Z-6) |
| `stayfrosty-code-and-files.png` | Python modules under `src/stayfrosty/`, files in git, data on disk |

All three images reflect decision D-004.

## 16. Open items

- The Assumed items in skills.md section 11 must be confirmed before M5. OD-1 no longer blocks the ice schema.
- M2 still needs the `policy/slate_protect.md` thresholds, taken from component specifications (OD-7), and the loader that reads them.
- OD-2, OD-3 and OD-5 to OD-13 are tracked in section 13.
