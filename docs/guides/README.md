# Framework guides

Each guide gives an agent a Convox sandbox through the framework's own tool mechanism: one sandbox per run,
`execute_command` and `code_run` as tools, and the sandbox deleted when the run ends. For LangChain Deep Agents use
[`langchain-convox`](../../libs/langchain-convox), and for CrewAI the Convox tools in the CrewAI tools package.
For any MCP client, see [MCP](../mcp.md).

| Framework | Language | Guide |
|---|---|---|
| OpenAI Agents SDK | Python | [openai-agents.md](openai-agents.md) |
| Pydantic AI | Python | [pydantic-ai.md](pydantic-ai.md) |
| Google ADK | Python | [google-adk.md](google-adk.md) |
| Mastra | TypeScript | [mastra.md](mastra.md) |
| Vercel AI SDK | TypeScript | [vercel-ai.md](vercel-ai.md) |

All of them need `CONVOX_DEPLOY_KEY` (a deploy key with the Sandbox role) and the framework's own model key.
