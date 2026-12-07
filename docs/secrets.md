# Secrets and domain allow-lists

Sandboxes run code you didn't write. Convox lets them call APIs with your keys without ever holding the keys, and
limits which domains they can reach at all.

Both need the sandbox agent (Convox built-in images, and every `Image` you build) and a console with
`SANDBOX_EGRESS_ENABLED`.

## Secrets

```python
from convox_sandbox import Convox, CreateSandboxFromSnapshotParams

cx = Convox()
cx.secrets.create("OPENAI_API_KEY", os.environ["OPENAI_API_KEY"], hosts=["api.openai.com"])

with cx.create(CreateSandboxFromSnapshotParams(secrets=["OPENAI_API_KEY"])) as sandbox:
    sandbox.process.exec("echo $OPENAI_API_KEY")  # convox-secret-openai-api-key-3f9a1c0d2e4b
    sandbox.process.code_run("from openai import OpenAI; print(OpenAI().models.list())")  # works
```

How it works:

1. The sandbox sees a placeholder in `$OPENAI_API_KEY`, never the value.
2. Its HTTP clients send traffic through a local proxy (`HTTPS_PROXY` is set for them). Requests to the secret's
   hosts leave through the Convox console over the sandbox's agent connection. Other hosts are reached directly.
3. The console terminates TLS with a certificate from your organization's own CA, which the sandbox trusts
   (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS` and others are set). It replaces the placeholder
   with the value **in request headers only**, then connects to the real host and verifies its certificate.
4. The value is sealed at rest, never returned by the API, and never written to logs or audit records.

Rules:

- A secret is only sent to its `hosts` (`api.openai.com`, or `*.example.com` for subdomains), and only over
  HTTPS. Over plain http, or to any other host, the placeholder goes out unchanged.
- `cx.secrets.update(name, value=...)` rotates a value. Running sandboxes use it within 30 seconds.
- Names are environment variable names (`A-Z`, `0-9`, `_`). `CONVOX_` is reserved.
- **List only hosts you trust.** A host that echoes request headers back, such as a debugging endpoint, would show
  the value to the sandbox.

## Domain allow-lists

```python
sandbox = cx.create(CreateSandboxFromSnapshotParams(domain_allow_list=["pypi.org", "*.pythonhosted.org"]))
```

The sandbox's pod gets no network of its own. Its only way out is the console, which allows the listed domains and
refuses everything else with 403. Secrets work the same way inside an allow-listed sandbox.

- Clients must honour `HTTPS_PROXY`. pip, npm, curl, git, requests, httpx and the OpenAI and Anthropic SDKs do.
  Tools that open raw sockets or resolve DNS themselves get no network.
- `domain_allow_list` needs network limits on the target (`network_policy_enable` on the rack) and can't be combined
  with `network_allow_list` or `network_block_all`.
- Traffic to allowed domains without a secret is tunnelled, not decrypted.

### Package registries

`convox_sandbox.network` has host lists for the common package managers, so you don't have to discover them
one 403 at a time. Combine them with your own hosts:

```python
from convox_sandbox import CreateSandboxFromSnapshotParams, network

sandbox = cx.create(
    CreateSandboxFromSnapshotParams(
        snapshot="convox-node",
        domain_allow_list=network.combine(network.NPM, network.GITHUB, ["api.openai.com"]),
    )
)
```

| Constant | For |
|---|---|
| `PYPI` | pip, uv, poetry |
| `NPM`, `YARN` | npm, pnpm, yarn |
| `GO` | Go modules |
| `MAVEN`, `GRADLE` | Maven and Gradle (use both for Gradle builds) |
| `NUGET` | dotnet restore |
| `CRATES` | cargo |
| `RUBYGEMS` | gem, bundler |
| `PACKAGIST` | composer |
| `HEX` | mix |
| `PUB` | dart pub |
| `CRAN` | `install.packages()` |
| `DEBIAN` | `sudo apt-get` in the built-in images |
| `GITHUB` | git over HTTPS, release downloads |

`combine()` drops duplicates and refuses more than 50 hosts. The JavaScript SDK has the same lists as
`network` in `@convox-dev/sandbox`.

**Prefer installing at build time.** Allow-listed downloads go through the console, which is fine for a few
packages and slow for large installs. Put dependencies in an `Image` (builds have open network access), then run
the sandbox with a tight allow-list or `network_block_all`.

## Limits

- An organization can have 100 secrets, each up to 16 KiB and 10 hosts. A sandbox can use 50 secrets and allow 50
  domains.
- Proxied traffic passes through the console, so its bandwidth counts there. Without an allow-list, only the secrets'
  hosts are proxied.
