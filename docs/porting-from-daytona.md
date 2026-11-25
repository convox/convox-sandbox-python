# Porting from Daytona

Most code ports with a rename.

| Daytona | Convox |
|---|---|
| `pip install daytona` | `pip install convox-sandbox` |
| `from daytona import Daytona, DaytonaConfig` | `from convox_sandbox import Convox, ConvoxConfig` |
| `AsyncDaytona` | `AsyncConvox` |
| `DaytonaConfig(api_key=..., api_url=..., target=...)` | `ConvoxConfig(deploy_key=..., api_url=..., target=...)` |
| `DAYTONA_API_KEY` | `CONVOX_DEPLOY_KEY` (a deploy key with Sandbox access) |
| `DAYTONA_API_URL` | `CONVOX_API_URL` (defaults to `https://console.convox.com`) |
| `DAYTONA_TARGET` (a region) | `CONVOX_TARGET` (a Convox Cloud machine or rack id) |
| `DaytonaError` | `ConvoxError` |
| `CreateSandboxFromImageParams`, `CreateSandboxFromSnapshotParams`, `Resources`, `CodeRunParams` | same names |
| `sandbox.process.exec`, `sandbox.process.code_run` | same |
| `sandbox.fs.upload_file`, `download_file`, `upload_files`, `download_files`, `list_files`, `get_file_info`, `create_folder`, `delete_file`, `move_files`, `set_file_permissions`, `find_files`, `search_files`, `replace_in_files` | same |
| `sandbox.start/stop/archive/delete`, `wait_for_sandbox_start/stop`, `set_labels`, `set_autostop_interval`, `set_auto_delete_interval`, `refresh_data` | same |
| `sandbox.process.create_pty_session`, `connect_pty_session`, `resize_pty_session`, `kill_pty_session`, `list_pty_sessions`, `get_pty_session_info`; `PtySize`, `PtyHandle` (`send_input`, `resize`, `wait`, `kill`, `disconnect`) | same |
| `sandbox.git.clone`, `status`, `add`, `commit`, `push`, `pull`, `branches`, `create_branch`, `delete_branch`, `checkout_branch` | same |
| `sandbox.get_preview_link(port)`, `create_signed_preview_url(port, expires_in_seconds)`, `expire_signed_preview_url(port, token)` | same; the header is `X-Convox-Preview-Token` |
| `sandbox.create_ssh_access(expires_in_minutes)`, `validate_ssh_access`, `revoke_ssh_access` | same, plus an optional `public_key` (see SSH below) |
| `from daytona import Image`; `Image.debian_slim`, `base`, `from_dockerfile`, `pip_install`, `pip_install_from_requirements`, `run_commands`, `env`, `workdir`, `add_local_file`, `add_local_dir`, `entrypoint`, `cmd`, `dockerfile()` | `from convox_sandbox import Image`, same methods |
| `daytona.create(CreateSandboxFromImageParams(image=Image...), on_snapshot_create_logs=...)` | same |
| `daytona.snapshot.create(CreateSnapshotParams(name, image), on_logs=...)`, `snapshot.get`, `snapshot.list`, `snapshot.delete` | same (`snapshot.list()` returns a list, built-ins first) |
| `CreateSandbox...Params(network_block_all=..., network_allow_list="1.2.3.0/24,...")` | same; at most 10 IPv4 CIDRs, and private ranges are never reachable |
| `otel_endpoint_override` | same: exported to the sandbox as `OTEL_EXPORTER_OTLP_ENDPOINT` |
| sandbox metrics (`convox.sandbox.cpu.utilization`, ...) | `sandbox.get_metrics()` (needs the agent) |
| webhooks configured in the dashboard | `cx.webhooks.create(url, events)`; verify with `convox_sandbox.webhooks.verify_signature` ([webhooks](webhooks.md)) |
| Daytona MCP server | `pip install 'convox-sandbox[mcp]'`; `convox-sandbox mcp` ([MCP](mcp.md)) |
| `@daytonaio/sdk` | `@convox/sandbox` (core lifecycle, process and files) |
| secrets injected by the proxy | `cx.secrets.create(name, value, hosts)`, then `secrets=[name]` at create ([secrets](secrets.md)) |
| `domain_allow_list` | same name, a list of domains (`*.example.com` for subdomains) |

Defaults match Daytona: 1 vCPU / 1 GiB / 3 GiB (max 4 / 8 / 10), auto-stop after 15 minutes, auto-delete
disabled (`0` deletes on stop), `create(timeout=60)`, language `python`.

**Bigger sandboxes.** On your own rack, an admin can raise the maximum in the rack's Sandboxes card (up to
16 vCPU / 64 GiB / 100 GiB). A Cloud machine allows one sandbox up to the machine's own size. Check
`cx.list_targets()[i].max_resources`. Java and .NET builds usually need `Resources(cpu=2, memory=4, disk=10)`.
A request bigger than any node can hold fails after the start timeout (10 minutes by default), with the
scheduler's reason in `error_reason`.

## Differences

- **Stopping keeps `$HOME`.** Where the target supports persistent volumes (`sandbox.volume` is `True`), the home
  directory lives on a volume that survives stop and start, and after `auto_archive_interval` stopped (7 days by
  default) it moves to object storage and the sandbox becomes `archived`, as with Daytona; `sandbox.archive()`
  does that at once, and `start()` restores it. Without a volume, stopping archives `$HOME` and start restores
  it. Either way, packages installed elsewhere (`apt`, `sudo pip`) don't survive; bake them into the image.
- **Images must be pinned.** `latest`, `stable` and `lts` tags are rejected; use a version tag or digest.
- **`fs.upload_files` returns per-file results** (`FileUploadResult(path, error)`) instead of raising on the first
  failure. `fs.download_files` does the same.
- **Errors are typed by status**: `ConvoxAuthError`, `ConvoxNotFoundError`, `ConvoxConflictError`,
  `ConvoxValidationError`, `ConvoxRateLimitError(retry_after)`, `ConvoxServerError`, plus `ConvoxConnectionError`
  and `ConvoxTimeoutError`. Each API error carries the server's `code`, `message` and `request_id`.
- **Sessions** keep Daytona's names (`create_session`, `execute_session_command(SessionExecuteRequest(...,
  run_async=True))`, `get_session_command`, `get_session_command_logs`, `send_session_command_input`,
  `delete_session`). The live-log call is `follow_session_command_logs(session_id, command_id, on_logs)` instead
  of `get_session_command_logs_async`. A session carries its working directory and exported variables from one
  command to the next. Sessions need the sandbox agent, which runs in Convox built-in images; other images get
  `ConvoxValidationError` with code `requires_sandbox_agent`.
- **Snapshots are built per target.** Rack registries aren't shared, so an `Image` or built snapshot is built
  on the target you create it on, and again the first time a sandbox on another target uses it. That sandbox
  stays `creating` while it builds, and `on_snapshot_create_logs` gets that build's output. An `Image` is cached
  under a name derived from its contents (`img-<hash>`), so the same `Image` builds once per target.
- **Built-in snapshots** are `convox-base`, `convox-python` and `convox-node`. From image version 0.3.0 they also
  include one per major language (`convox-go`, `convox-java`, `convox-dotnet`, `convox-rust`, `convox-ruby`,
  `convox-php`, `convox-cpp`, `convox-elixir`, `convox-dart`, `convox-r`) and `convox-universal` ([languages](languages.md)). Names starting with `convox-` are
  reserved.
- **`sandbox.snapshot_fs(name)`** saves the sandbox's `$HOME` as a snapshot; new sandboxes from it start with
  those files on the same image. Daytona has no equivalent for container sandboxes.
- **Image entrypoints don't run.** Every `Image` gets the sandbox agent as a final layer, and sandboxes start the
  agent as their first process, so an image's `ENTRYPOINT`/`CMD` are recorded but not run.
- **Warm pools** are configured from the SDK (`cx.warm_pools.create(CreateWarmPoolParams(snapshot=..., min=2))`)
  rather than by Convox. As with Daytona, a create is served warm only when its target, snapshot and resources
  match the pool and it passes no `env_vars`.
- **Terminals, git, previews and SSH need the sandbox agent**, which runs in Convox built-in images and in every
  `Image` you build; other images get `requires_sandbox_agent`.
  - A `PtyHandle` delivers output to `on_data` while `wait()` runs, or returns it from `read()`; there is no
    background reader thread. Its connection replays the terminal's recent output, so reconnecting shows the screen.
  - Git credentials are used for one call and never stored in the repository.
  - Preview URLs look like `https://3000-<sandbox id>.<preview domain>`; signed ones put a token where the id is.
  - SSH has no gateway hostname. `create_ssh_access()` installs your `public_key` (or generates a key pair and
    returns `private_key` once) and returns a `command` that tunnels through `convox sandbox proxy`. From a shell,
    `convox sandbox ssh <id>` does it all; `convox sandbox ssh-config <id>` prints an entry for scp and VS Code
    Remote. Both read `CONVOX_DEPLOY_KEY`.
- **Network limits are enforced by the target's network policies.** A console with
  `SANDBOX_NETWORK_LIMITS_ENABLED` off refuses `network_block_all` and `network_allow_list`
  (`network_limits_unavailable`) rather than ignoring them, and so does a rack without network policies.
  `domain_allow_list` routes everything through the console's egress proxy, so clients must honour `HTTPS_PROXY`.
- **Usage, not billing.** `cx.get_usage(from_, to)` reports recorded vCPU-, memory- and disk-seconds per target.
- **Secrets are substituted in HTTPS request headers only**, to the hosts listed for each secret
  ([secrets](secrets.md)).
- **Not yet available:** Daytona's shared volumes (`daytona.volume`), the stateful interpreter and chart capture.
- **Targets, not regions.** A target is one of your Convox Cloud machines (isolated with gVisor) or a rack your
  organization enabled for sandboxes (standard containers). `Convox().list_targets()` shows them.
