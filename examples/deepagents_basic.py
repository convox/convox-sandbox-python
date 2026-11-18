"""A Deep Agent that writes and runs code in a Convox sandbox.

pip install langchain-convox langchain-anthropic
export CONVOX_DEPLOY_KEY=... ANTHROPIC_API_KEY=...
"""

from deepagents import create_deep_agent
from langchain_convox import ConvoxSandbox, create_client

with create_client().create() as sb:
    agent = create_deep_agent(
        model="anthropic:claude-sonnet-5-5",
        backend=ConvoxSandbox(sandbox=sb),
        interrupt_on={"execute": False},
    )
    task = "Write fizzbuzz.py for 1..15 and run it."
    result = agent.invoke({"messages": [{"role": "user", "content": task}]})
    print(result["messages"][-1].content)
