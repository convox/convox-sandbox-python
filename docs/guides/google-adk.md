# Google ADK

```bash
pip install convox-sandbox google-adk
```

ADK turns plain functions into tools from their signatures and docstrings. Create the sandbox before the agent and
delete it when the session ends.

```python
from convox_sandbox import Convox
from google.adk.agents import Agent

cx = Convox()
sandbox = cx.create()


def execute_command(command: str) -> dict:
    """Run a shell command in the sandbox.

    Args:
        command: The command, run by /bin/sh -c.

    Returns:
        The exit code and combined output.
    """
    res = sandbox.process.exec(command, timeout=300)
    return {"exit_code": res.exit_code, "output": res.result}


def run_python(code: str) -> dict:
    """Run Python code in the sandbox.

    Args:
        code: The Python source.

    Returns:
        The exit code and output.
    """
    res = sandbox.process.code_run(code, timeout=300)
    return {"exit_code": res.exit_code, "output": res.result}


root_agent = Agent(
    name="coder",
    model="gemini-2.0-flash",
    instruction="Solve the task by running code in the sandbox. Check your work by running it.",
    tools=[execute_command, run_python],
)
```

Run it with `adk run` or `adk web` from the agent's directory, and call `sandbox.delete()` when you are done (or set
`auto_delete_interval=0` so it is deleted when it stops).
