# StayFrosty

![StayFrosty control system view](docs/images/stayfrosty-control-system.png)

> **Status: v0.1 alpha. Local only. Design stage.**

StayFrosty is a local-first system that keeps PC components cool enough for a long life without making unnecessary fan noise. It logs hardware sensors and process load, computes metrics that tell sustained heating from brief spikes, and lets an advisory agent ask for and rank fan-curve options under change control.

> **Warning:** Changing fan curves can cause overheating and hardware damage. This software is experimental and provided without warranty. Keep an independent hard fallback in your fan software or BIOS.

The detailed design is in [docs/design-v0.1.md](docs/design-v0.1.md). Design decisions are logged in [docs/decisions.md](docs/decisions.md).

## Why

Most fan curves react to every temperature spike, so the fans ramp up and down for bursts that don't matter. What wears components out is time spent hot and large, repeated thermal cycles. StayFrosty measures those and proposes curves that respond to sustained heating and ignore transients.

## Concepts

| Name | What it is |
|---|---|
| **slate** | Sensor time series (HWiNFO64 CSV logs) and the wear metrics built from them |
| **chalk** | Process and resource load at each timestamp, split into private (raw) and public (sanitised) stores |
| **ice** | The deterministic service between frosty and the fan software. It knows the config format, drafts and scores options, validates them, and produces the diff. frosty reaches it only through intent-level MCP tools. Curves are under git change control. |
| **frosty** | The advisory AI coordinator. It notices when process load is not producing an efficient cooling response, asks ice for options, and ranks them. It never sees curves or config files and never writes to ice. |

## Architecture

```
PRIVATE                                     PUBLIC (local, read-only to frosty)
HWiNFO CSV -> bronze -> ingest_clean.py -> silver -> slate gold ------+
                                                                      +--> mcp_server.py <--> frosty
collect_chalk.py -> chalk_private -> sanitise_chalk.py -> chalk gold -+          ^             |
                                        policy/ (md + yaml, read-only) -----------+             | intent / options
                                                                                                v
CHANGE CONTROL:  ice (search, backtest, validate, diff) -> you review and approve -> fan software
```

1. HWiNFO64 logs sensors to CSV. The CSV and the bronze data are private.
2. `ingest_clean.py` maps columns through an allowlist, drops everything else and writes silver. `build_slate_gold.py` builds gold tables: minute rollups, sustained-breach events and degree-hours.
3. `collect_chalk.py` records process load into a private store. `sanitise_chalk.py` is a one-way sanitiser that writes a public copy holding only closed-list categories in one-minute buckets, and `build_chalk_gold.py` summarises it.
4. `mcp_server.py` is a read-only MCP server that exposes named tools over slate and public chalk, plus intent-level tools backed by ice.
5. Frosty notices a disturbance and asks ice for options in intent terms. It never sees curves.
6. `ice` searches within bounds, backtests, validates and stages options with a diff. You review the diff and load the file. The fan software keeps its own hard fallback.

![StayFrosty code and files view](docs/images/stayfrosty-code-and-files.png)

## Trust zones

![StayFrosty trust zones view](docs/images/stayfrosty-trust-zones.png)

| Zone | Contents | Who may read it |
|---|---|---|
| Private | HWiNFO64 CSV, bronze data, raw chalk, the real fan config | Only `ingest_clean.py`, `sanitise_chalk.py`, ice and the user |
| Public (local, read-only to frosty) | Silver and gold data, public chalk, policy files, MCP server, frosty | frosty, through MCP tools only |
| Change control | ice, staged options, your approval, the fan software | The user. frosty can call ice's tools but cannot write here |

Data crosses from private to public in three places only: `ingest_clean.py` for sensor data, `sanitise_chalk.py` for process data, and ice for fan config data, where only neutral labels and numbers come out. Nothing in the public zone has a path to the private zone. Frosty cannot write to change control. The rules (Z-1 to Z-6) are in the [design document](docs/design-v0.1.md).

## Policy files

The two competing objectives live in separate Markdown files in `policy/`. Each has YAML front matter for numbers that code can parse and validate, and prose for people and for frosty. Keeping them apart means the balance between protection and quiet can be changed in one reviewable place. Neither file contains fan curves; those live in ice. All thresholds live in these files and nowhere else.

**`slate_protect.md` defines what "protected" means.**

- Temperature thresholds per component, including the reference temperature for degree-hours and a warning margin below the throttle point.
- The persistence window: how long a reading must stay above a threshold to count as sustained.
- The filter time constant and the rule for projecting the temperature trend.
- The throttle override: a temperature near the limit at which fans ramp immediately.
- Limits on thermal cycles, such as the maximum temperature swing per cycle. Enabled when cycle counting is added (after M2).
- Definitions of each metric, and what counts as a protection failure. A protection failure is the highest-priority problem.

**`silent_night.md` defines what "unnecessary noise" means.**

- The noise weight, lambda, and a fan power weight, in the objective: `J = protection penalty + lambda * (noise + power term)`.
- Noise-versus-duty data from the user's own fan calibration, so duty can be converted to dB.
- Optional quiet hours or noise ceilings.
- Limits on how often fan speed may change.
- When noise is acceptable (for example, a sustained high load) and when it is not (a ramp for a brief spike).

**`bounds.yaml` holds the hard limits** that no option can break: the duty floor above the fan start speed, the maximum step per change, the fixed top-of-curve rule, and the ranges ice may search.

ice reads all three, scores each option with the objective above, with protection as a hard constraint and noise and estimated fan power as the cost. frosty reads the policy through the tools and ranks the options ice returns. The agent cannot edit any of these files.

## How the data is stored (no Parquet expertise needed)

StayFrosty keeps its data in **Parquet files**. Think of a Parquet file as a compressed spreadsheet that stores each column together and remembers each column's type (number, timestamp, text). A hardware log can have hundreds of sensor columns, but any one question needs only a few. With Parquet the program reads only those columns, so queries are fast and files are small. A CSV can't do that. You never need to open these files by hand. If you want to look inside, the free DuckDB command line, Python (Polars or pandas) and many spreadsheet add-ins can read them.

Data moves through three stages, often called **bronze, silver and gold**. Each stage is a folder of Parquet files:

| Stage | Plain meaning | Example |
|---|---|---|
| **bronze** | The data exactly as it arrived. Never edited, so any mistake later can be fixed by rerunning from here. Private. | The raw HWiNFO CSV, converted to Parquet with no changes |
| **silver** | Cleaned and standardised: correct types, UTC timestamps, units fixed, duplicates removed, allowlisted columns only. | One tidy table of sensor readings |
| **gold** | Summaries built for answering questions. | Per-minute averages, sustained-breach events, degree-hours |

Gold tables exist at different time resolutions (for example 1 second, 1 minute, 15 minutes) so the same question can be asked at the right scale: "was this a spike or a sustained rise?"

## Design principles

- **Sustained, not transient:** filter with a time constant near the heatsink's, require persistence, project the trend, and override near the throttle point.
- **Wear proxies:** degree-hours above a reference temperature, and thermal cycles weighted by temperature swing.
- **Deterministic maths, reasoning agent:** metrics, search and backtests run in tested code. The agent reasons over their results.
- **ice knows, frosty coordinates:** frosty states what it noticed and what it wants. ice knows the fan software and the levers.
- **Advisory only:** the agent never writes to the fan software. Every change is a reviewed, validated diff.
- **Guardrails:** schema validation, a duty floor above the fan start speed, a maximum step per change, and a fixed top-of-curve rule.
- **Attribution:** fan duty and ice version are logged with sensors, so the agent can separate load effects from its own earlier changes.

## Design choices

| Choice | Why |
|---|---|
| Parquet for storage | Small, typed, fast, and readable by many tools. Not tied to one product. |
| Polars for ingest, cleaning and gold tables; DuckDB for the MCP query layer | Polars is fast and strict on wide Parquet data and scans lazily. The filter and the breach detection are sequential, so they run as tested plain-Python functions (decision D-005). DuckDB runs read-only SQL over the public Parquet files behind the MCP tools. The two exchange data through Arrow. |
| Bronze, silver, gold stages | Raw data stays reproducible; summaries can be rebuilt at any time. |
| Public and private zones | Raw sensor logs and process data can reveal the machine and what a user does, so the raw versions never reach the agent. |
| Categories only for process data | Process names are text that third parties partly control, and they reveal what the user runs. A closed list of categories cannot carry instructions (decision D-001). |
| Deterministic ice, exposed over MCP at intent level | One place holds the fan software knowledge, results are reproducible, and the check on frosty does not depend on a model. frosty never sees curves (decision D-004). |
| Named tools, not free SQL | The agent can only ask bounded, tested questions. |
| Maths in code, reasoning in the agent | Results are reproducible and testable. |
| Agent proposes, human approves | A wrong fan curve can damage hardware. |
| Independent hard fallback | Safety must not depend on this software. |
| Local model by default | Data derived from private logs stays on the machine. |

## Privacy model

Process names, titles, paths and network endpoints can reveal what a user does, and raw sensor logs and fan configs may carry machine-identifying labels. So raw process data, the raw HWiNFO log and the real fan config never leave the private zone.

- The HWiNFO64 CSV and bronze data are private. `ingest_clean.py` is the only code that reads them. It maps columns through an allowlist and drops the rest before anything reaches silver.
- Raw chalk is stored separately from public chalk.
- One sanitiser is the only code that reads the private chalk store. It maps each process to a category from a closed list and buckets time. Only categories leave the private zone. No process names or pseudonyms do (decision D-001).
- The real fan config holds hardware identifiers. ice reads it privately and returns only neutral labels and numbers (Z-6).
- The MCP server opens only the public data, read-only, and cannot reach private paths.
- The real allowlist is kept out of the repository.

## Security

**Scope.** Version 0.1 runs entirely on one machine, with no network service and no cloud component beyond an optional hosted model. The threats below are the ones that remain even in a local-only setup.

### What could be compromised

| Asset | Threat | Impact |
|---|---|---|
| Fan configuration (ice) | Tampering, or an unreviewed or bad change | Overheating and hardware damage |
| Private process data | Leaking into the agent's view, logs, or the repository | Reveals what the user runs, browses or works on |
| Real allowlist | Theft or accidental commit | Reveals which applications you run |
| The agent (frosty) | Prompt injection through text in the data it reads | Unsafe or misleading options |
| ice tools | Crafted parameters from frosty, or identifiers leaking back out | Misleading options, or hardware details exposed |
| MCP server and query engine | Over-privileged access to the user's files | Data exposure or file changes |
| Data files | Corrupted or maliciously crafted files | Crashes or unexpected behaviour |
| Dependencies | Compromised or vulnerable packages | Code running with the user's privileges |
| Public repository | Real data, keys or hardware details committed | Permanent public exposure |

### Requirements

**Must**

- **SEC-1: Human approval.** The agent never writes to the fan software or to ice. Every change is a proposed diff that the user reviews and applies.
- **SEC-2: Validation.** Every option passes schema checks and the hard bounds in `bounds.yaml` (duty floor, maximum step, top-of-curve rule) before it can be applied.
- **SEC-3: Independent fallback.** The fan software or BIOS keeps a full-speed fallback above a high temperature that this project cannot modify.
- **SEC-4: Private store isolation.** Only the sanitiser reads private chalk, and only `ingest_clean.py` reads the private HWiNFO CSV and bronze data. The MCP server and the agent have no path, credential or connection to either.
- **SEC-5: No free text to the agent.** Process names, window titles, command lines and text from the fan config never reach the agent. Only categories and neutral labels from closed lists do, so attacker-controlled text cannot be used for prompt injection.
- **SEC-6: Read-only, named tools.** The MCP server opens public data read-only and exposes only fixed tools with validated parameters. It does not expose raw SQL. The ice tools stage options and never apply them.
- **SEC-7: Locked-down query engine.** DuckDB opens the data read-only with external access disabled and the configuration locked. The allowed directory holds only public data, because allowed directories can otherwise permit writes.
- **SEC-8: Secrets out of the repository.** The real allowlist lives in a protected local file outside the repository. It is listed in `.gitignore`.
- **SEC-9: No sensitive data in git.** Only synthetic fixtures and example files are committed. Scan the history for secrets before the first push and on every change.
- **SEC-16: ice interface.** frosty's inputs to ice use a closed vocabulary with validated parameters. ice's outputs carry neutral labels and numbers only. There is no apply tool, and each change id is bound to a hash of the base config.

**Should**

- **SEC-10: Least privilege.** Run the collector, sanitiser and MCP server as an ordinary user, never as administrator. Run the MCP server under a separate OS account or in a container with no network access, where practical.
- **SEC-11: Trusted inputs only.** Ingest only files the user's own tools produced. Don't open data files from other people.
- **SEC-12: Dependency hygiene.** Pin versions with a lockfile, run a vulnerability audit in CI, and review new dependencies.
- **SEC-13: Change history.** Keep ice in git, with signed commits where possible, so every change is attributable and reversible.
- **SEC-14: Logging.** Log every tool call and every proposal, without logging private data.
- **SEC-15: Model-provider awareness.** A local model keeps all data on the machine. If frosty uses a hosted model, treat every tool result as leaving the machine, so public chalk, slate and ice outputs must be safe to share on that basis.

### Code checking

- Deterministic checks run in CI on every pull request: ruff, mypy, pytest, pip-audit, gitleaks and a licence scan.
- CodeQL code scanning runs on every pull request (free for public repositories).
- An AI pull request reviewer (for example CodeRabbit) may comment, but its output is advisory. It cannot merge, and changes to `policy/` and `bounds.yaml` always need human review.
- Reviewers see everything in the repository, so only synthetic data is ever committed (SEC-9).

### Out of scope for v0.1

Network exposure, multi-user access, remote MCP servers, a model inside ice, and defence against an attacker who already has administrator access to the machine. Any move to a cloud deployment needs its own threat model. Unofficial FanControl plugins that let an AI assistant change curves directly, such as the experimental FanControl.MCP plugin, bypass ice and are not used.

## Model runtime

Frosty needs a model that can call the read-only MCP tools. The default is a local model served by **LM Studio**, so data derived from private logs never leaves the machine. The runtime is replaceable: frosty talks to any MCP-capable client or OpenAI-compatible endpoint.

| Option | Role | Status |
|---|---|---|
| LM Studio | Local runtime, MCP host and local API server | Default for M5 |
| Hosted model API | Stronger reasoning; data leaves the machine (SEC-15) | Optional |
| Unsloth | Fine-tuning and quantisation; exports GGUF for LM Studio | Not used in v0.1 (Track B) |

LM Studio settings for safety:

- Leave "Serve on Local Network" off.
- Turn on "Require Authentication".
- Allow API clients to call servers from `mcp.json` only if frosty needs it, since those servers can reach files and private data.
- Add only the StayFrosty MCP server. MCP servers can run arbitrary code and use your files and network, so don't install untrusted ones.

## Dependencies

StayFrosty needs no database server, no cloud service and no open network port. Everything runs on one Windows machine. Pin exact versions in a lockfile when the code is written; versions are deliberately not listed here.

### External software (installed separately)

| Item | Used for | Milestone |
|---|---|---|
| Windows 10/11 | Platform for HWiNFO, the collector and Task Scheduler | All |
| [HWiNFO64](https://www.hwinfo.com/) | Sensor logging to CSV. Free for personal and non-commercial use only; commercial use needs a Pro licence. | M1 |
| [FanControl](https://github.com/Rem0o/FanControl.Releases) (Rem0o) | Applies the curves and holds the hard fallback. Config version 291 is the first adapter target (decision D-003). | M5 |
| GPU vendor driver and tools (for NVIDIA, `nvidia-smi`) | Per-process GPU use for chalk | M3 |
| Python 3 (a current, supported version) | Everything else | All |
| git | Change control for ice and the repository | All |
| Windows Task Scheduler | Scheduled logging and pipeline runs | M1, M3 |
| LM Studio (or another MCP-capable client or hosted model API) | Runs frosty | M5 |

HWiNFO, FanControl, vendor GPU tools and LM Studio are third-party software under their own terms. They are not part of this repository and must not be redistributed with it.

### Python packages: runtime

| Package | Used for | Milestone |
|---|---|---|
| `polars` | Ingest and cleaning of HWiNFO data into typed Parquet, and the gold tables (lazy scans read only the columns needed) | M1 |
| `pyarrow` | Reading and writing Parquet; used by DuckDB's Polars integration | M1 |
| `duckdb` | SQL over Parquet; the query engine behind the MCP tools | M5 |
| `numpy`, `scipy` | Projection and fitting the thermal model | M4 |
| `psutil` | Per-process CPU, memory, disk and system network | M3 |
| `nvidia-ml-py` | GPU use per process (alternative to parsing `nvidia-smi`) | M3 |
| `pyyaml` | Reading config and policy front matter | M1 |
| `tzdata` | Time zone data on Windows, which has none for Python (installed on Windows only) | M1 |
| `jsonschema` | Validating ice's neutral schema and options | M5 |
| `fastmcp` (or the official `mcp` SDK) | The MCP server | M5 |
| LLM client library for the chosen provider | Frosty's reasoning, if using a hosted model | M5 |
| `rainflow` | Thermal cycle counting | After M2 |

Convert Polars data with `.to_numpy()` when passing it to scipy, matplotlib or `rainflow`.

### Development and security tooling

| Tool | Used for |
|---|---|
| `pytest` | Unit tests with synthetic fixtures |
| `hypothesis` | Property tests for the sanitiser and parsers (optional) |
| `ruff`, `mypy` | Linting, formatting and type checks |
| `pre-commit` | Runs checks before each commit |
| `pip-audit` | Vulnerability scan of dependencies (SEC-12) |
| `pip-licenses` (or `licensecheck`) | Licence scan of the dependency tree |
| `gitleaks` or `detect-secrets` | Scans for secrets before pushing (SEC-9) |
| `uv`, `pip-tools` or Poetry | Lockfile and reproducible installs |
| `matplotlib` | Plots for checking results (optional) |
| GitHub Actions, CodeQL | CI for tests, audits and code scanning |

### Not required

- No database server (DuckDB is embedded and reads Parquet files directly).
- No cloud analytics or storage services in v0.1. A hosted model is optional (see SEC-15).
- No web server, open port, Spark or Hadoop.

API keys for a hosted model and the real allowlist must never be committed (SEC-8).

## Licences

StayFrosty is MIT licensed. It lists dependencies and does not bundle them.

| Item | Licence | Note |
|---|---|---|
| `fastmcp` | Apache-2.0 | Checked on PyPI |
| `rainflow` | MIT | Checked on PyPI |
| Other Python packages | Checked in CI | The licence scan fails the build on GPL, AGPL or unknown licences |
| HWiNFO64 | Freeware, non-commercial only | Not redistributed. Commercial use needs Pro. |
| Fan software, GPU drivers | Vendor terms | Not redistributed |
| LM Studio | Vendor terms | Not redistributed |
| Unsloth (not used) | Check per component | Core and UI components may carry different licences. Check each model's licence too. |
| n8n (not used) | Sustainable Use License | Not open source: personal and internal use only |
| Agent Lightning (not used) | MIT | Optional, later |
| Fabric, Copilot Studio (not used) | Vendor terms, paid | Optional learning port only |

This project is not affiliated with HWiNFO, NVIDIA, LM Studio, Unsloth, Microsoft, Rem0o or any fan-software vendor. Hosted-model providers have their own terms on data use and retention. Rerun the licence scan before adding any track below.

## Planned layout

```
config/    sensors.yaml, allowlist.example.yaml
policy/    slate_protect.md, silent_night.md, bounds.yaml
src/       stayfrosty/ (slate/, chalk/, ice/, mcp/, frosty/, backtest/)
tests/     fixtures/ (synthetic data only)
docs/      decisions.md, design-v0.1.md, images/
examples/  fancontrol_config.example.json
```

All code lives in one package, `stayfrosty`, so that a local `mcp` module cannot shadow the MCP library (decision D-002). The agent subpackage is named `frosty` (decision D-004). `src/stayfrosty/ice/skills.md` documents the FanControl configuration format for ice (decision D-003). The example config is minimal (one fan, one CPU, one GPU, one NVMe drive), so it does not show the logic of a full multi-GPU system.

## Roadmap

### Core (v0.1, local only)

| Milestone | Deliverable | Tools introduced |
|---|---|---|
| M1 Ingest | Repo setup and CI (ruff, mypy, pytest, pip-audit, gitleaks, licence scan, CodeQL). HWiNFO CSV to typed Parquet (bronze, silver). | Polars, PyArrow |
| M2 Gold metrics | Minute rollups, sustained-breach events, degree-hours | Polars, plain-Python maths (decision D-005) |
| M3 Chalk | Collector, sanitiser and public Parquet joined to slate | psutil |
| M4 Backtest | Thermal model fit and replay of logged load under candidate curves | numpy, scipy |
| M5 Agent | ice option search and intent tools, MCP server, frosty requesting and ranking options, with a baseline comparison against ice alone | LM Studio (default local runtime), FastMCP, DuckDB |

Cycle counting (`rainflow`) is added after M2, once the sustained-heating metrics are validated.

### Optional tracks (after M5)

Each track is independent and has an entry condition. None may weaken SEC-1 to SEC-9.

| Track | What it adds | Entry condition | Licence or cost note |
|---|---|---|---|
| A: Notifications | **n8n** sends an alert when frosty files a proposal | M5 working; a real need for alerts beyond a local message | Sustainable Use License, not open source. Task Scheduler covers scheduling, so n8n is optional. Bind it to localhost. |
| B: Model tuning | **Unsloth** fine-tunes or quantises a model, exported as GGUF for LM Studio | A baseline evaluation shows a stock model's proposals are poor | Check the licence of each model and Unsloth component used |
| C: Offline optimisation | **Agent Lightning** improves prompts or the model using the M4 backtest as the reward | Track B, or a stable backtest scoring function | MIT. Training runs only on logged replays, never on live fan changes. Trained models are still subject to SEC-1 and SEC-2. |
| D: Cloud learning port | **Microsoft Fabric** (Eventhouse, Activator) and **Copilot Studio** reimplement the transient-vs-sustained rule as a comparison | Core complete; synthetic or public sensor data only | Cloud services with metered or tenant licensing. Prices change often. |

Track D is a learning exercise separate from the local product. Private chalk and real logs never go to a cloud service, and a cloud version needs its own threat model.

Later: per-process network data and multi-grain gold tables.

### Order and gates

1. Finish M1 to M5 first, with LM Studio as the only model runtime.
2. At M5, compare frosty with ice's option search run on a schedule without a model. If frosty adds no measurable gain, reduce its role before adding any track.
3. Treat Tracks A to D as separate decisions, each recorded in `docs/decisions.md` with the entry condition met.
4. Before any track starts, rerun the licence scan and update the Licences table.

## What not to commit

No real logs, private chalk, real allowlists, or personal fan configurations. Use synthetic fixtures and example files only. Do not include hostnames, usernames, serial numbers or exact hardware lists in examples.

## Name

The name is a nod to Corporal Hicks in *Aliens* (1986). StayFrosty is not affiliated with or endorsed by the film's rights holders. Now somebody wake up Hicks.

## Licence

MIT. See [LICENSE](LICENSE).
