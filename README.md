# Convox Sandboxes for Python

| Package | Description |
|---|---|
| [`convox-sandbox`](libs/convox-sandbox) | The SDK: `from convox_sandbox import Convox` |
| [`langchain-convox`](libs/langchain-convox) | LangChain Deep Agents backend: `ConvoxSandbox(sandbox=...)` |

Docs: [porting from Daytona](docs/porting-from-daytona.md), [secrets and domain allow-lists](docs/secrets.md),
[webhooks](docs/webhooks.md),
[MCP server](docs/mcp.md) (`pip install 'convox-sandbox[mcp]'`, then `convox-sandbox mcp`), and
[framework guides](docs/guides/README.md) for the OpenAI Agents SDK, Pydantic AI and Google ADK.

## Development

```bash
uv sync
uv run pytest                                  # unit tests, no network
uv run ruff check && uv run ruff format --check
uv run mypy libs/convox-sandbox/src
uv run python scripts/generate_sync.py         # regenerate _sync from _async after editing _async
uv run python scripts/generate_sync.py --check # CI: fails when _sync is stale
```

`convox_sandbox/_async` is hand-written. `convox_sandbox/_sync` is generated from it; never edit it by hand.

### Integration tests

Against a real deployment. All three variables are required; the suite never falls back to a default API URL:

```bash
CONVOX_DEPLOY_KEY=... CONVOX_API_URL=... CONVOX_TARGET=<rack> uv run pytest -m integration
```

### langchain-convox

`libs/langchain-convox` is its own uv project (deepagents needs Python 3.11+, the SDK supports 3.10) and depends on
the SDK by path. Its integration suite is LangChain's `SandboxIntegrationTests`:

```bash
cd libs/langchain-convox
uv run pytest tests/unit_tests
CONVOX_DEPLOY_KEY=... CONVOX_API_URL=... CONVOX_TARGET=<rack> uv run pytest -m integration
```

### The API contract

`spec/sandboxes.v1.yaml` is the OpenAPI contract the Console serves. Unit-test fixtures are validated against it.

### Releasing

Publishing a GitHub Release uploads a package to PyPI through trusted publishing (no API tokens), with build
attestations. The release tag picks the package and must match the version in its `pyproject.toml`:

| Release tag | Publishes |
|---|---|
| `vX.Y.Z` | `convox-sandbox` from `libs/convox-sandbox` |
| `langchain-convox-vX.Y.Z` | `langchain-convox` from `libs/langchain-convox` |

Bump the version in `pyproject.toml` first. A version that is already on PyPI cannot be uploaded again.
