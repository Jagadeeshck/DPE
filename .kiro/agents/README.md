# Coding Agents (one per workstream)

Each `<name>.json` is a Kiro custom agent definition (Kiro CLI format: `name`, `description`, `prompt`, `tools`, `allowedTools`, `toolsSettings`, `resources`). I chose it because the repository had no existing agent examples, and this is the documented format for `.kiro/agents/`. The format was not verified against a running Kiro install.

| Agent | Workstream |
|---|---|
| `control-plane-agent` | 1 Control plane, tenancy and governance |
| `store-agent` | 2 State and migrations |
| `worker-agent` | 3 Worker and state backends |
| `aws-adapter-agent` | 4 AWS adapter |
| `gcp-adapter-agent` | 5 GCP adapter |
| `azure-adapter-agent` | 6 Azure adapter |
| `observability-agent` | 7 Observability, delivery and SRE |
| `agents-agent` | 8 Agents |
| `frontend-agent` | 9 Frontend |
| `quality-delivery-agent` | 10 Quality, delivery, licensing and branding |
| `connectors-agent` | 11 External connectors |

## What each file contains

- `prompt`: owned paths, forbidden paths (every other workstream's paths), consumed contracts in `docs/contracts/`, skills, test commands, and rules (tenant scoping, no raw secrets, never edit released migrations, no apply by agents).
- `toolsSettings.fs_write.allowedPaths`: write restriction to the owned path globs. It enforces the boundary mechanically in addition to the prompt.
- `resources`: steering files, the design spec, contracts, and the skills the agent uses (`.kiro/skills/<name>/SKILL.md`).

## Notes

- Steering files and skills are created by other tasks in the spec. Resource globs that match nothing are harmless until then.
- Test paths (`tests/<area>/`) follow the planned layout and may not exist yet.
- `docs/contracts/` belongs to `quality-delivery-agent`, except `connector-contract.md`, which `connectors-agent` owns.
- Branches use `ws-<n>/<topic>`. Agents never merge or apply infrastructure.
