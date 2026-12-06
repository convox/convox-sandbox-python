# Languages and toolchains

A sandbox can run any language. Pick a built-in snapshot for the language your agent works in. Each one is a
small image with that toolchain ready, so nothing gets installed at run time.

```python
from convox_sandbox import Convox, CreateSandboxFromSnapshotParams, Resources
from langchain_convox import ConvoxSandbox
from deepagents import create_deep_agent

sb = Convox().create(
    CreateSandboxFromSnapshotParams(
        snapshot="convox-go",
        resources=Resources(cpu=2, memory=4, disk=10),
    )
)
agent = create_deep_agent(model=model, backend=ConvoxSandbox(sandbox=sb))
agent.invoke({"messages": [{"role": "user", "content": "write a Go web server with tests and run them"}]})
```

## Built-in snapshots

| Snapshot | Toolchain | Also covers |
|---|---|---|
| `convox-python` (default) | Python 3.12, pip, venv | |
| `convox-node` | Node 22, npm | JavaScript, TypeScript |
| `convox-go` | Go 1.25 (`GOPATH=~/go`) | |
| `convox-java` | Temurin JDK 21, Maven, Gradle 8 | Kotlin, Scala, Groovy (through Gradle or Maven) |
| `convox-dotnet` | .NET SDK 8 | C#, F# |
| `convox-rust` | Rust stable, cargo | |
| `convox-ruby` | Ruby 3.3, gem, bundler | |
| `convox-php` | PHP 8.2, composer | |
| `convox-cpp` | gcc, clang, cmake, ninja, gdb, valgrind | C, C++ |
| `convox-elixir` | Elixir 1.17, Erlang/OTP 27, mix | Erlang |
| `convox-dart` | Dart 3 | |
| `convox-r` | R 4 (CRAN), Rscript | |
| `convox-universal` | all of the above | for agents that don't know the language up front |
| `convox-base` | Debian, Python 3.11 | build your own on top |

The new snapshots ship with sandbox image version 0.3.1 and appear once your console uses it.

Every language snapshot also has:
- Python 3 with `uv`, so an agent's helper scripts and Deep Agents' file tools work;
- gcc, g++ and make, for native extensions in pip, npm, gem and others;
- `git`, `curl`, `rsync`, `jq`;
- `mise`, which installs any other language or version without sudo: `mise use -g node@22`, `mise use -g zig`,
  `mise use -g java@17`, `mise use -g swift`, …

Package installs work as the `convox` user without sudo:
- `pip install` goes to `~/.local`;
- `gem install` goes to `~/.gem`;
- `cargo install` writes to the shared cargo home;
- R's `install.packages()` goes to `~/.local/lib/R`.

## Which one to use

- **The agent always works in one language** (a Java code reviewer, a Go service generator): use that
  language's snapshot. These images are 1.4–2.5 GB, and 1.3 GB of that is a shared base: once a node has
  pulled one language image, the next one downloads only its toolchain (0.1–1.2 GB).
- **The language is only known at run time** (a general coding agent): use `convox-universal`. It's about 7 GB,
  so the first sandbox on each node waits for a longer pull. Keep a warm pool to hide that:
  `cx.warm_pools.create(CreateWarmPoolParams(snapshot="convox-universal", min=2))`.
- **A language or version not listed:** run `mise` inside any snapshot, or build your own once (below).

**Sizing.** JVM, .NET and Rust builds want more than the 1 GiB default: start at `Resources(cpu=2, memory=4,
disk=10)`. Image layers don't count against `disk`; your build output and package caches do.

## Your own toolchain: build once

`Image.base(...)` starts from any public image and adds the sandbox agent. Terminals, sessions, git,
previews and secrets all work. The first create on a target builds it; later creates reuse it.

```python
from convox_sandbox import CreateSandboxFromImageParams, Image

image = Image.base("swift:6.0-bookworm")
sb = cx.create(CreateSandboxFromImageParams(image=image), timeout=900)
```

**Install packages in the image, not at run time.** Builds have open network access. Sandboxes with
`domain_allow_list` or `network_block_all` can't reach package registries, and allow-listed downloads pass
through the console, which is slow for large installs.

If the base image's `ENTRYPOINT` doesn't run its arguments, clear it with `.entrypoint([])`.

## A raw image without the agent

`CreateSandboxFromImageParams(image="golang:1.25")` starts without a build, but only the exec and file APIs
work. Terminals, sessions, git, previews, SSH and secrets need the agent, so use `Image.base(...)` instead.
