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
