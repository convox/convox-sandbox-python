# OpenAI Agents SDK

```bash
pip install convox-sandbox openai-agents
```

```python
import asyncio

from agents import Agent, Runner, function_tool
from convox_sandbox import AsyncConvox


async def main() -> None:
    async with AsyncConvox() as cx:
        sandbox = await cx.create()
        try:

            @function_tool
            async def execute_command(command: str) -> str:
                """Run a shell command in the sandbox and return its exit code and output."""
                res = await sandbox.process.exec(command, timeout=300)
                return f"exit {res.exit_code}\n{res.result}"

            @function_tool
            async def run_python(code: str) -> str:
                """Run Python code in the sandbox and return its output."""
                res = await sandbox.process.code_run(code, timeout=300)
                return f"exit {res.exit_code}\n{res.result}"

            agent = Agent(
                name="coder",
                instructions="Solve the task by running code in the sandbox. Check your work by running it.",
                tools=[execute_command, run_python],
            )
            result = await Runner.run(agent, "What is the 30th Fibonacci number? Compute it.")
            print(result.final_output)
        finally:
            await sandbox.delete()


asyncio.run(main())
```

The OpenAI Agents SDK also speaks MCP: `convox-sandbox mcp` (see [MCP](../mcp.md)) gives an agent the full tool
set, including sandbox creation, through `MCPServerStdio`.
