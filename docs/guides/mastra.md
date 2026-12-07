# Mastra

```bash
npm install @convox-dev/sandbox @mastra/core zod
```

```ts
import { Agent } from "@mastra/core/agent";
import { createTool } from "@mastra/core/tools";
import { openai } from "@ai-sdk/openai";
import { Convox, type Sandbox } from "@convox-dev/sandbox";
import { z } from "zod";

function sandboxTools(sandbox: Sandbox) {
  return {
    executeCommand: createTool({
      id: "execute-command",
      description: "Run a shell command in the sandbox and return its exit code and output.",
      inputSchema: z.object({ command: z.string() }),
      execute: async ({ context }) => {
        const res = await sandbox.process.executeCommand(context.command, { timeout: 300 });
        return { exitCode: res.exitCode, output: res.result };
      },
    }),
    runPython: createTool({
      id: "run-python",
      description: "Run Python code in the sandbox and return its output.",
      inputSchema: z.object({ code: z.string() }),
      execute: async ({ context }) => {
        const res = await sandbox.process.codeRun(context.code, { timeout: 300 });
        return { exitCode: res.exitCode, output: res.result };
      },
    }),
  };
}

const sandbox = await new Convox().create();
try {
  const agent = new Agent({
    name: "coder",
    instructions: "Solve the task by running code in the sandbox. Check your work by running it.",
    model: openai("gpt-4o"),
    tools: sandboxTools(sandbox),
  });
  const res = await agent.generate("What is the 30th Fibonacci number? Compute it.");
  console.log(res.text);
} finally {
  await sandbox.delete();
}
```
