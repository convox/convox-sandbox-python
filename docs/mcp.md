# MCP server

`convox-sandbox mcp` serves Convox sandboxes to any MCP client over stdio: Claude Code, Claude Desktop, Cursor, the
OpenAI Agents SDK, and others.

```bash
pip install 'convox-sandbox[mcp]'
```

Tools: `create_sandbox`, `list_sandboxes`, `get_sandbox`, `start_sandbox`, `stop_sandbox`, `delete_sandbox`,
`execute_command`, `code_run`, `write_file`, `read_file` (up to 1 MiB), `list_files` and `get_preview_link`.

## Claude Code

```bash
claude mcp add convox-sandbox --env CONVOX_DEPLOY_KEY=$CONVOX_DEPLOY_KEY -- convox-sandbox mcp
```

## Cursor and other clients

Most clients take a JSON entry like this (`.cursor/mcp.json` for Cursor):

```json
{
  "mcpServers": {
    "convox-sandbox": {
      "command": "convox-sandbox",
      "args": ["mcp"],
      "env": { "CONVOX_DEPLOY_KEY": "…", "CONVOX_TARGET": "…" }
    }
  }
}
```

The server reads `CONVOX_DEPLOY_KEY`, `CONVOX_API_URL` and `CONVOX_TARGET`. Use a deploy key with the Sandbox role
and nothing else: the client can run any command in the sandboxes it creates, but not reach your apps. Pair it
with the client's own approval prompts if commands should be reviewed before they run.

The tools act only on sandboxes the server created in this run, so text that reaches the model through a web page or
a file cannot stop, read or delete your organization's other sandboxes. Set `CONVOX_SANDBOX_MCP_ALL=1` to let it
manage every sandbox the deploy key can reach.

In Python you can embed it: `from convox_sandbox.mcp_server import create_server`.
