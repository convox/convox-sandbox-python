# convox-sandbox

Isolated Linux sandboxes for AI agents, running on your own Convox racks.

```bash
pip install convox-sandbox
```

```python
from convox_sandbox import Convox

cx = Convox()  # CONVOX_DEPLOY_KEY, CONVOX_API_URL and CONVOX_TARGET from the environment
sandbox = cx.create()
print(sandbox.process.exec("echo 'Hello, World!'").result)
sandbox.delete()
```

## Authentication

Create a deploy key with **Sandbox access** in the Convox Console (Organization → Deploy Keys) and export it:

```bash
export CONVOX_DEPLOY_KEY=...
```

Deploy keys without a role can't use sandboxes; the API answers `403 roleless_deploy_key` and the SDK raises
`ConvoxAuthError`.

## Using it

```python
from convox_sandbox import Convox, CreateSandboxFromImageParams, Resources, FileUpload

with (
    Convox() as cx,
    cx.create(
        CreateSandboxFromImageParams(image="python:3.12-slim-bookworm", resources=Resources(cpu=2, memory=4))
    ) as sandbox,
):  # deleted when the block exits
    res = sandbox.process.exec("python -c 'print(6 * 7)'", timeout=60)
    print(res.exit_code, res.result)  # a non-zero exit code is returned, not raised

    sandbox.fs.upload_file(b"print('hi')", "/home/convox/app.py")
    print(sandbox.process.exec("python app.py", cwd="/home/convox").result)

    results = sandbox.fs.upload_files([FileUpload(source=b"1", destination="/home/convox/a.txt")])
    print([r.error for r in results])  # per-file results, never raised
```

Async code uses `AsyncConvox`, with the same methods:

```python
async with AsyncConvox() as cx, await cx.create() as sandbox:
    print((await sandbox.process.exec("uname -a")).result)
```

## Behaviour worth knowing

- `process.exec` merges stdout and stderr into `result`. A command that hits its timeout returns
  `exit_code == 124` and `timed_out=True` with the partial output. The default timeout is 10 seconds; pass
  `timeout=0` for no limit.
- Output is capped at 10 MiB per command (`truncated=True` past that).
- Stopping a sandbox archives its home directory and restores it on start. Anything installed outside
  `$HOME` doesn't survive a stop.
- Sandboxes stop after 15 minutes without activity (`auto_stop_interval`, 0 disables).
- `create` retries safely: every create carries an `Idempotency-Key`, so a network retry never makes a second
  sandbox. Commands are never retried.
- A rack runs sandboxes once an organization admin enables it. Sandboxes are standard containers unless the
  rack is given a runtime class such as gVisor; see [isolation](https://github.com/convox/convox-sandbox-python/blob/master/docs/isolation.md).

See [porting from Daytona](https://github.com/convox/convox-sandbox-python/blob/master/docs/porting-from-daytona.md).
