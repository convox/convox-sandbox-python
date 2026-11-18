# langchain-convox

[Convox Sandboxes](https://pypi.org/project/convox-sandbox/) as a sandbox backend for LangChain
[Deep Agents](https://github.com/langchain-ai/deepagents). The agent's shell commands and file tools run in an
isolated sandbox on your Convox Cloud machine or your own Convox rack.

```bash
pip install langchain-convox
export CONVOX_DEPLOY_KEY=...   # a Convox deploy key with Sandbox access
```

```python
from deepagents import create_deep_agent
from langchain_convox import ConvoxSandbox, create_client

with create_client().create() as sb:  # the sandbox is deleted when the block exits
    agent = create_deep_agent(model=model, backend=ConvoxSandbox(sandbox=sb))
    agent.invoke({"messages": [{"role": "user", "content": "write and run fizzbuzz.py"}]})
```

`create_client()` is `convox_sandbox.Convox` with this integration named in the User-Agent; any `Convox` client
works.

## Behaviour

- Commands get 30 minutes unless the agent passes a timeout (`ConvoxSandbox(sandbox=sb, timeout=...)` changes the
  default; 0 means no limit). A command that times out returns exit code 124 and the output so far.
- stdout and stderr are merged. A non-zero exit code is returned to the agent, not raised.
- Uploads and downloads report per-file errors (`file_not_found`, `permission_denied`, `is_directory`,
  `invalid_path`); relative paths are rejected without a request.
- Platform failures (an expired key, a deleted sandbox, the network) raise `convox_sandbox.ConvoxError` so outages
  stay visible.

To have a human approve each command, use Deep Agents' own interrupt:
`create_deep_agent(..., interrupt_on={"execute": True})`.

The async methods (`aexecute`, `aupload_files`, ...) run the sync implementation in a thread, as other Deep Agents
backends do.
