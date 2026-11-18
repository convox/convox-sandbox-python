# Pydantic AI

```bash
pip install convox-sandbox pydantic-ai
```

```python
from dataclasses import dataclass

from convox_sandbox import Convox, Sandbox
from pydantic_ai import Agent, RunContext


@dataclass
class Deps:
    sandbox: Sandbox


agent = Agent(
    "openai:gpt-4o",
    deps_type=Deps,
    instructions="Solve the task by running code in the sandbox. Check your work by running it.",
)


@agent.tool
def execute_command(ctx: RunContext[Deps], command: str) -> str:
    """Run a shell command in the sandbox and return its exit code and output."""
    res = ctx.deps.sandbox.process.exec(command, timeout=300)
    return f"exit {res.exit_code}\n{res.result}"


@agent.tool
def run_python(ctx: RunContext[Deps], code: str) -> str:
    """Run Python code in the sandbox and return its output."""
    res = ctx.deps.sandbox.process.code_run(code, timeout=300)
    return f"exit {res.exit_code}\n{res.result}"


with Convox() as cx, cx.create() as sandbox:
    result = agent.run_sync("How many primes are below 10,000? Compute it.", deps=Deps(sandbox))
    print(result.output)
```

`with cx.create() as sandbox` deletes the sandbox when the block ends.
