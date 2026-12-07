# Vercel AI SDK

```bash
npm install @convox-dev/sandbox ai @ai-sdk/openai zod
```

```ts
import { openai } from "@ai-sdk/openai";
import { Convox } from "@convox-dev/sandbox";
import { generateText, stepCountIs, tool } from "ai";
import { z } from "zod";

const sandbox = await new Convox().create();
try {
  const { text } = await generateText({
    model: openai("gpt-4o"),
    stopWhen: stepCountIs(10),
    system: "Solve the task by running code in the sandbox. Check your work by running it.",
    prompt: "How many primes are below 10,000? Compute it.",
    tools: {
      executeCommand: tool({
        description: "Run a shell command in the sandbox and return its exit code and output.",
        inputSchema: z.object({ command: z.string() }),
        execute: async ({ command }) => {
          const res = await sandbox.process.executeCommand(command, { timeout: 300 });
          return { exitCode: res.exitCode, output: res.result };
        },
      }),
      runPython: tool({
        description: "Run Python code in the sandbox and return its output.",
        inputSchema: z.object({ code: z.string() }),
        execute: async ({ code }) => {
          const res = await sandbox.process.codeRun(code, { timeout: 300 });
          return { exitCode: res.exitCode, output: res.result };
        },
      }),
    },
  });
  console.log(text);
} finally {
  await sandbox.delete();
}
```

This uses AI SDK 5 (`inputSchema`, `stopWhen`). On AI SDK 4, use `parameters` and `maxSteps: 10` instead.
