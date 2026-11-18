# crewAI PR: Convox sandbox tools

Branch `feat/convox-sandbox-tools` in the `crewai-pr/` checkout of `crewAIInc/crewAI` (not committed or pushed).

## Before opening

1. `uv sync --package crewai-tools` at the repo root, then install `convox-sandbox` (from PyPI once published).
2. `cd lib/crewai-tools && uv run pytest tests/tools/convox_sandbox_tool_test.py`
3. `cd lib/crewai-tools && uv run python src/crewai_tools/generate_tool_specs.py`. The repo's spec workflow
   only runs for PRs from branches in crewAI's own repo, so a fork PR must commit the regenerated
   `tool.specs.json` itself.
4. `uv run ruff check lib/crewai-tools && uv run ruff format --check lib/crewai-tools`
5. `cd docs && mintlify broken-links`
6. Run the Daytona page's examples, renamed, against staging (`docs/edge/en/tools/ai-ml/convox.mdx`).

## Title

feat(tools): add Convox sandbox tools (exec, python, files)

## Description

Adds `ConvoxExecTool`, `ConvoxPythonTool` and `ConvoxFileTool`, which run commands, Python and file operations
in [Convox](https://convox.com/) sandboxes, on Convox Cloud machines (gVisor-isolated) or on the user's own
Convox racks.

The tools mirror the Daytona sandbox tools one-to-one: the same base-tool fields, the same three lifecycle modes
(ephemeral, persistent, attach), the same `active_sandbox_id`/`close()` behaviour, and the same input schemas
and file actions. Differences:

- Credentials: `deploy_key` / `CONVOX_DEPLOY_KEY` (a Convox deploy key with Sandbox access), plus
  `CONVOX_API_URL` and `CONVOX_TARGET`.
- `exists` treats only a not-found error as "does not exist"; other failures surface.
- No parent-directory pre-create on write, because Convox uploads create parents.

Changes:

- `lib/crewai-tools/src/crewai_tools/tools/convox_sandbox_tool/` (base, exec, python, file tools, README)
- exports in `crewai_tools/tools/__init__.py` and `crewai_tools/__init__.py`
- `convox = ["convox-sandbox~=0.1"]` extra in `lib/crewai-tools/pyproject.toml`
- `lib/crewai-tools/tests/tools/convox_sandbox_tool_test.py` (SDK mocked; lifecycle modes, config, every file
  action, validation, missing-SDK error)
- `docs/edge/{en,ar,ko,pt-BR}/tools/ai-ml/convox.mdx` and `docs/docs.json` nav entries for each locale
- regenerated `lib/crewai-tools/tool.specs.json`

## Checklist

- [x] English page, with `ar`, `ko` and `pt-BR` translations; code blocks unchanged
- [x] `docs/docs.json` nav entries for each locale
- [ ] `tool.specs.json` regenerated
- [ ] Tests pass in the repo's environment
