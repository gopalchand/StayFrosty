# Decision log

Decisions that change the design. Each has a stable ID.

## D-001: Public chalk holds categories only

- **Status:** accepted, 2026-12-26
- **Closes:** OD-4 in [design-v0.1.md](design-v0.1.md)

### Context

frosty reads public chalk through MCP tools. Process names are text that third parties partly control, and models cannot reliably tell data from instructions, so text in a tool result can act as a prompt injection ([OWASP: MCP tool poisoning](https://community.owasp.org/attacks/MCP_Tool_Poisoning), [Systematic Analysis of MCP Security](https://arxiv.org/html/2508.12538v1)). Names, even pseudonymised ones, also reveal what the user runs. A hosted model would see every tool result (SEC-15).

### Decision

- `sanitise_chalk.py` maps each process to a category from a closed list that the user defines in a local allowlist, and outputs only the category and one-minute buckets.
- No process names, titles, command lines, paths or pseudonyms leave the private zone.
- The HMAC key is no longer needed and is removed from the design. The real allowlist stays outside git (SEC-8).

### Consequences

- frosty cannot tell two applications apart if they share a category.
- `pseudonym_id` is removed from `chalk_public`.
- The `keyring` dependency was only for the HMAC key and is removed.
- If categories are too coarse, add a finer category to the allowlist mapping. Do not add names.

### Revisit trigger

Reopen only if M4 backtests show the categories cannot explain the logged load and finer categories did not help.

## D-002: Code lives in the stayfrosty package under src/

- **Status:** accepted, 2026-12-26

### Context

The first layout put top-level packages directly in `src/` (`slate`, `chalk`, `ice`, `mcp`, `agent`). A top-level `mcp` package would shadow the official MCP library, which the project may use for the MCP server. Short generic names such as `chalk` and `ice` could also clash with other installed packages.

### Decision

- All code lives in one package, `stayfrosty`, at `src/stayfrosty/`, with subpackages `slate`, `chalk`, `ice`, `mcp`, `agent` and `backtest`.
- The first module, `ingest_clean.py`, is at `src/stayfrosty/slate/`.

### Consequences

- Imports read `stayfrosty.slate.ingest_clean`. `stayfrosty.mcp` does not hide the MCP library, because imports are absolute.
- The empty `src/slate/`, `src/chalk/`, `src/ice/`, `src/mcp/` and `src/agent/` placeholder folders are obsolete.

Amended by D-004: the `agent` subpackage is named `frosty`.

## D-003: ice uses a validating FanControl adapter

- **Status:** accepted, 2026-12-26
- **Closes:** OD-1 in [design-v0.1.md](design-v0.1.md), for the first adapter

### Context

OD-1 blocked the ice schema until a sanitised fan software config existed. The owner supplied one for FanControl (config version 291). FanControl is closed source and publishes no schema, so the format rests on the example, its documentation and the owner's reports. The public example, `examples/fancontrol_config.example.json`, is deliberately minimal: one control, one CPU, one GPU, one NVMe drive and no motherboard sensor. A full system has more of each.

### Decision

- ice has one FanControl adapter, keyed on `__VERSION__`. It rejects versions it does not know.
- The adapter may edit only the `Points` of Graph curves, `HysteresisConfig` values and the `SelectedTime` of Time Average sensors, all within `policy/bounds.yaml`.
- Mix function numbers are copied unchanged. Unknown keys are copied through unchanged.
- [skills.md](../src/stayfrosty/ice/skills.md) is the format reference. Every statement in it is tagged File, Docs, Reported or Assumed.
- Real configs and their history stay in a private repository. The public repository holds only the minimal synthetic example.

### Consequences

- Adapter tests need a larger generated fixture than the example: several GPUs and NVMe drives, motherboard sensors, flat curves, hidden controls and duplicate fan sensors. It is synthetic, and no real config is committed.
- Code written only against the minimal example would miss multi-sensor mixes and controls that use their own curve. Tests must cover them.
- The Assumed items in skills.md section 11 must be confirmed before M5.
- The backtest replays raw temperatures through the Time Average windows, because the app already smooths each source.

### Revisit trigger

Reopen if a FanControl release changes the config format, or a test contradicts an Assumed item.

## D-004: ice is a deterministic service exposed to frosty over MCP

- **Status:** accepted, 2026-12-26
- **Amends:** Z-5, T-8 and T-9, and the `agent` subpackage name in D-002

### Context

The owner wants frosty to be a coordinator that does not know about fan config files or curves. frosty notices when a disturbance (process load) does not lead to an efficient cooling response, and asks ice for options. ice holds the knowledge of the format and the levers. The goal is to minimise noise and fan power while protecting components.

An "ice agent" (a model inside ice) was considered and rejected. It would add a second AI component inside the layer that is meant to be the deterministic check on frosty.

### Decision

1. ice is deterministic code. No model runs inside it.
2. ice drafts options by a deterministic search over its levers (curve points, hysteresis values and Time Average windows), within `policy/bounds.yaml`. Each option is scored by the backtest, which runs inside ice. Search order and seeds are fixed.
3. ice is exposed to frosty over MCP at intent level through `describe_levers`, `request_options` and `explain_option`. frosty never sees curve points, config JSON, identifiers or nicknames.
4. frosty's inputs use a closed vocabulary with validated parameters. ice's outputs carry only neutral labels (such as gpu or nvme) and numbers (new zone rule Z-6).
5. There is no apply tool. ice stages options with a diff. Each change id is bound to a hash of the base config, and a stale id is rejected. The user loads the validated file (SEC-1).
6. The objective weights stay in `policy/`. frosty cannot change them. The objective is noise plus an estimated fan power, with protection as a hard constraint.
7. The `agent` subpackage is renamed `frosty`.
8. There is no "ice agent". If a second agent is ever needed, name it for its role and record a decision. Candidate names: gritter (prepares or applies changes), rime (reviews proposals), thaw (rollback), floe (monitors after a change).

### Consequences

- T-8 (`get_current_curve`) and T-9 (`run_backtest`) are replaced. The proposal document carries an intent and a change id, not a curve.
- Z-5 changes: frosty may call ice's tools but cannot write to change control. ice is the only crossing for fan config data (Z-6).
- The ice tools run behind the MCP server and read the private fan config. OD-5 (a separate OS account or container) becomes more important and is decided at the start of M5.
- frosty's value has to be shown. At M5, run ice's option search on a schedule with no model and compare it with frosty's choices on logged scenarios.
- skills.md stays the reference for people and coding tools. No model reads it at run time.

### Risks

| ID | Risk | Mitigation |
|---|---|---|
| R-1 | The search overfits the logged load | Held-out evaluation, narrow lever ranges, hard bounds |
| R-2 | Backtest error ranks options wrongly (OD-2) | Report held-out error. Mark option effects advisory when error is large |
| R-3 | The fan power estimate is wrong: real fans deviate from the cube law, and fan power is small next to component power | Treat noise as the main term. Keep the power term advisory. Make no claim of system power savings |
| R-4 | frosty adds nothing over a scheduled ice search | Baseline comparison at M5. Shrink frosty's role if there is no measurable gain |
| R-5 | The ice tools are a new attack surface | Closed vocabulary, parameter validation, size and rate limits, no apply tool, separate process or account (OD-5) |
| R-6 | ice output leaks hardware details | Neutral labels from a closed list. Tests with hostile nicknames and identifiers |
| R-7 | FanControl assumptions in skills.md are wrong | Confirm the Assumed items before M5. Adapter tests on a larger generated fixture |
| R-8 | A staged option goes stale after the config changes | Bind each change id to a hash of the base config. Reject stale ids |
| R-9 | Naming and scope drift (an "ice agent" returns) | This decision. A new decision for any new component |

### Revisit trigger

Reopen if the M5 baseline shows frosty adds no value, or if deterministic search cannot find options a human accepts.

## D-005: The gold build uses Polars and plain-Python maths

- **Status:** accepted, 2026-12-26
- **Amends:** the statement in design section 5 and the README that DuckDB SQL builds the gold tables

### Context

The M2 scaffold computes the filtered temperature (M-1) and the sustained-breach events (M-2). Both are sequential: each output depends on the previous state, the samples are irregularly spaced, and the breach detector needs hysteresis and gap handling. SQL window functions express this poorly. Polars is already a dependency since M1, and plain functions on lists are easy to test without a data-frame library.

### Decision

1. `src/stayfrosty/slate/metrics.py` holds the maths as pure Python functions on sequences. No threshold has a default, because safe values come from policy and component specifications (OD-7).
2. `src/stayfrosty/slate/build_slate_gold.py` reads one silver file with Polars, calls the functions and writes the gold tables as Parquet. Protection parameters are passed in. A policy loader for `policy/slate_protect.md` comes later.
3. DuckDB is not used for the gold build. It stays the read-only query engine behind the MCP tools (M5, SEC-7).
4. `breach_events` gains a `peak_filtered` column. `peak` is the raw peak.
5. The minute statistics use a linear-interpolation 95th percentile.

### Consequences

- The `duckdb` dependency moves from M2 to M5. `numpy` and `scipy` move from M2 to M4, because M2 no longer needs them.
- M-1, M-2, M-5 and the minute statistics are implemented. M-3 (trend and projection) and M-4 (throttle override) are not yet. M-4 belongs mostly to ice.
- The metric tests need no data-frame library. The gold builder tests use the synthetic HWiNFO fixture.
- Samples with a missing value are dropped for that sensor only.
- The loops run in Python. Roughly 43,000 samples per day at a 2 second interval is fine for the scaffold.

### Revisit trigger

Reopen if a full build on real logs takes longer than a few minutes, or if M-3 is simpler in SQL.
