# LangChain integration listing (draft)

File as an "Integration listing" issue on `langchain-ai/docs` once `langchain-convox` is on PyPI and the
standard tests pass against staging on both target kinds.

- **Package:** `langchain-convox` (PyPI)
- **Integration type:** Deep Agents sandbox backend (`deepagents.backends.sandbox.BaseSandbox`)
- **Class:** `langchain_convox.ConvoxSandbox`
- **Repository:** https://github.com/convox/convox-sandbox-python/tree/main/libs/langchain-convox
- **docs_url:** https://docs.convox.com/sandboxes/langchain
- **Standard tests:** `langchain_tests.integration_tests.SandboxIntegrationTests`. Seven tests are marked
  non-strict xfail: six glob tests and `test_write_existing_file_fails`. With the latest releases
  (deepagents 0.7.34, langchain-tests 1.1.9), `BaseSandbox.glob` returns absolute paths and `BaseSandbox.write`
  overwrites, while those tests expect names and a failure. Every `BaseSandbox` backend, including
  langchain-daytona, fails them with this pair. Worth reporting to `langchain-ai/deepagents`.
- **Description:** Isolated sandboxes for Deep Agents on Convox Cloud machines (gVisor) or your own Convox racks.
  Authenticated with Convox deploy keys.
