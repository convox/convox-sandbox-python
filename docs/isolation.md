# Isolation

Sandboxes run code you didn't write: an agent's commands, a user's script. This page covers what protects the
rest of your rack from that code, and how to make it stronger. `cx.list_targets()` reports each target's
`isolation`:

| Value | Meaning |
|---|---|
| `none` | The rack does not isolate sandbox networking: `network_policy_enable` is off, the rack is not on AWS, or the Console holds no parameters for the rack and cannot tell. A runtime class does not change this. |
| `standard` | Network isolation is on and sandboxes are regular containers. |
| `hardened` | Network isolation is on and sandboxes run under the target's runtime class. |

## What every sandbox gets

| Protection | Effect |
|---|---|
| Non-root user | Code runs as `convox` (uid 1000). `sudo` works inside the container only. |
| No Kubernetes API token | The pod mounts no ServiceAccount token, so code can't call the cluster API. |
| Seccomp `RuntimeDefault` | The container runtime's default filter blocks dangerous syscalls (kernel modules, `mount`, `reboot`, …). |
| No raw sockets | `NET_RAW` is dropped, so no packet crafting or spoofing (`ping` doesn't work). |
| No inbound traffic | Other pods, including other sandboxes, can't connect to a sandbox. |
| No private networks | The instance metadata endpoint (IMDS), the cluster and your VPC are unreachable. The internet is reachable unless you restrict it. |
| CPU, memory and disk limits | A sandbox can't starve its node; filling its disk evicts only that sandbox. |
| Network limits (optional) | `network_block_all`, `network_allow_list` (CIDRs) or `domain_allow_list`. |

> **Warning:** the three network rows apply only on a rack with `network_policy_enable=true`. On a rack where
> it is off, a sandbox still starts, and it can reach other pods, the rack API, your VPC and (unless
> `pod_imds_block_enabled` is on) the instance metadata endpoint. Such a rack reports `isolation: none`, and
> the Console shows the same warning on the rack's sandbox settings.

## Standard isolation (racks with `network_policy_enable=true`)

Sandboxes are regular containers (runc) and share the node's kernel. A kernel exploit could escape to the
node, and from there reach whatever else runs on it. That's fine for code you mostly trust, such as your own
agent on your own repositories. For untrusted code, add one or both of the options below.

### Option 1: a dedicated node pool

Keep sandboxes on nodes that run nothing else, so an escape can't reach your apps.

1. Add a dedicated node group to the rack. Nodes get the label `convox.io/label=sandbox` and a taint that keeps
   your apps off them:
   ```bash
   cat > sandbox-nodes.json <<'EOF'
   [{"id": 201, "type": "m6i.xlarge", "min_size": 1, "max_size": 5, "label": "sandbox", "dedicated": true}]
   EOF
   convox rack params set additional_node_groups_config=sandbox-nodes.json -r <rack>
   ```
   If the rack already has `additional_node_groups_config`, add this entry to the existing array instead of
   replacing it. On a Karpenter rack, add a pool to `additional_karpenter_nodepools_config` with
   `"name": "sandbox", "dedicated": true`; its nodes are labelled `convox.io/nodepool=sandbox`.
2. In the console, open the rack → **Settings** → **Sandboxes**, and set **Node labels** to
   `convox.io/label=sandbox` (or `convox.io/nodepool=sandbox` on Karpenter). Save.

New sandboxes now run only on those nodes, and your apps never do.

### Option 2: gVisor (hardened isolation)

gVisor gives each sandbox its own user-space kernel, so code never talks to the node's kernel directly. Most
software runs unchanged; some low-level features (`io_uring`, FUSE, some `/proc` details) behave differently,
and syscall-heavy work is slower.

1. Add a gVisor node pool to the rack with `"gvisor": true` (rack version with gVisor support required):
   ```bash
   cat > sandbox-nodes.json <<'EOF'
   [{"id": 201, "type": "m6i.xlarge", "min_size": 1, "max_size": 5, "label": "sandbox", "dedicated": true, "gvisor": true}]
   EOF
   convox rack params set additional_node_groups_config=sandbox-nodes.json -r <rack>
   ```
   On a Karpenter rack, use `additional_karpenter_nodepools_config` with `"name": "sandbox", "dedicated": true, "gvisor": true`.
   The nodes boot with a pinned, checksum-verified gVisor release. The rack creates the `gvisor` RuntimeClass and allows
   it for sandboxes; you don't need to set `sandbox_runtime_classes`.
2. In the rack's **Sandboxes** card, set **Runtime class** to `gvisor` and save. The save checks the rack allows it.
   On a rack with `network_policy_enable=true` the card then shows **Hardened isolation**, and the target reports
   `isolation: hardened`; without it the target still reports `none`. The runtime class places sandboxes on the
   gVisor nodes itself, so no node labels are needed.

If a node can't download gVisor when it boots, it still joins the rack, but gvisor sandboxes fail to start on it.
They never fall back to standard containers.

Running sandboxes keep their runtime until they restart.

## Cloud machines

Sandboxes on Convox Cloud machines are not available yet.
