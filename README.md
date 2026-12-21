# ⛵ Cluster Template

This template deploys one Kubernetes cluster at home, on bare metal or on virtual machines (VMs). It makes the setup simpler, so that more people can use Kubernetes. It is based on my [home-ops](https://github.com/onedr0p/home-ops) repository, and it is a starting point for anyone who wants to manage their own Kubernetes environment.

The project uses [makejinja](https://github.com/mirkolenz/makejinja) to render the Talos, Kubernetes and Flux configuration of your cluster from one [cluster.toml](./cluster.sample.toml) file. [pydantic](https://docs.pydantic.dev/) validates that file and fills in the default values.

## ✨ Features

The template deploys a Kubernetes cluster on [Talos Linux](https://github.com/siderolabs/talos). [Flux](https://github.com/fluxcd/flux2) syncs the cluster from the Git provider of your choice: GitHub, GitLab, Gitea, Forgejo, Codeberg or a self-hosted server. The Flux setup follows fixed design choices. [sops](https://github.com/getsops/sops) manages the secrets. As an optional add-on, [cloudflared](https://github.com/cloudflare/cloudflared) gives access to your applications from outside your local network.

You need some knowledge of [containers](https://opencontainers.org/), [YAML](https://noyaml.com/) and [Git](https://git-scm.com/). You also need a domain. The Cloudflare add-on needs a Cloudflare account. Internal-only clusters, and clusters that you expose through another DNS host, do not need one.

The template includes these components:

- [flux](https://github.com/fluxcd/flux2)
- [cilium](https://github.com/cilium/cilium)
- [cert-manager](https://github.com/cert-manager/cert-manager)
- [reloader](https://github.com/stakater/Reloader)
- [coredns](https://github.com/coredns/coredns)
- [metrics-server](https://github.com/kubernetes-sigs/metrics-server)
- [tuppr](https://github.com/home-operations/tuppr)
- [prometheus-operator-crds](https://github.com/prometheus-community/helm-charts/tree/main/charts/prometheus-operator-crds)
- [envoy-gateway](https://github.com/envoyproxy/gateway), for ingress (the traffic that comes into the cluster)

These add-ons are optional. See [Add-ons](#add-ons).

- Cloudflare ([external-dns](https://github.com/kubernetes-sigs/external-dns) and [cloudflared](https://github.com/cloudflare/cloudflared)), for public DNS, trusted certificates and ingress
- [spegel](https://github.com/spegel-org/spegel)
- [descheduler](https://github.com/kubernetes-sigs/descheduler)
- For home DNS, [k8s_gateway](https://github.com/k8s-gateway/k8s_gateway), or [external-dns](https://github.com/kubernetes-sigs/external-dns) for UniFi or Pi-hole

Other features:

- [mise](https://mise.jdx.dev/) manages the development environment and the tasks.
- [GitHub Actions](https://github.com/features/actions) runs the workflow automation.
- [Renovate](https://www.mend.io/renovate) updates the dependencies.
- [flate](https://github.com/home-operations/flate) shows the diffs of Flux `HelmRelease` and `Kustomization` resources.

## 🚀 Let's Go!

The setup has 6 stages. Do the stages in order.

### Stage 1: Hardware Configuration

The hardware that you choose has a large effect on the stability and the availability of the cluster:

- Use bare metal, not a virtualization platform such as Proxmox. Proxmox with enterprise drives can work for tests or for carefully tuned clusters. But Proxmox adds layers where I/O contention (many processes that wait for the same disk) can occur, mostly with consumer drives.
- Enterprise NVMe or SATA SSDs are the most reliable, and used drives are no exception. Consumer SSDs can cause latency spikes, data corruption and fsync delays, mostly in clusters with more than one node. fsync is the call that writes data to the disk. Do not use HDDs.
- Replicated storage, for example Rook-Ceph or Longhorn, must always use dedicated disks, separate from the control plane and etcd nodes. Worker nodes give you more choice, but do not use risky configurations for stateful workloads.

These guidelines are a minimum, not a guarantee. Test and benchmark your hardware with realistic workloads.

> [!IMPORTANT]
> If you have 3 or more nodes, make 3 of them controller nodes. This gives a highly available control plane. If one controller fails, the control plane continues to work. This project lets all nodes run workloads, so worker nodes are optional.
>
> Minimum system requirements:
>
> | Role           | Cores | Memory | System Disk    |
> | -------------- | ----- | ------ | -------------- |
> | Control/Worker | 4     | 16GB   | 256GB SSD/NVMe |

### Stage 2: Machine Preparation

1. Go to the [Talos Linux Image Factory](https://factory.talos.dev) and follow the instructions. Choose only the system extensions that you need. Some extensions need more configuration, and without it Talos can fail to boot. For an Intel CPU, start with `i915`, `intel-ucode` and `mei`. For an AMD CPU, start with `amdgpu` and `amd-ucode`. You can add more system extensions after Talos is installed and works.

2. At the end, you download a Talos Linux ISO image, or a RAW image for single-board computers (SBCs). Write down the schematic ID (the ID of your image customization). You need it in Stage 5.

3. Write the ISO or RAW image to a USB drive, and boot your nodes from it.

4. Make sure that your nodes are on the network. Replace `192.168.1.0/24` with the network of your nodes:

    ```sh
    nmap -Pn -n -p 50000 192.168.1.0/24 -vv | grep 'Discovered'
    ```

### Stage 3: Local Workstation

> [!TIP]
> Make your repository `Public`. When you ask for help, other people can then look at it.

1. Click the green `Use this template` button at the top of this page to create a new repository. Clone the new repository and `cd` into it. You can also use the [GitHub CLI](https://cli.github.com/):

    ```sh
    export REPONAME="home-ops"
    gh repo create $REPONAME --template onedr0p/cluster-template --public --clone
    cd $REPONAME
    ```

    If you do not use GitHub, any other Git provider also works: GitLab, Gitea, Forgejo, Codeberg or a self-hosted server. Create an empty repository on your provider. Download this template with `git clone --depth 1 https://github.com/onedr0p/cluster-template`. Initialize it again with `git init`, and push it to your repository.

2. Install the [Mise CLI](https://mise.jdx.dev/getting-started.html#installing-mise-cli) on your workstation.

3. Activate Mise in your shell. Follow the [activation guide](https://mise.jdx.dev/getting-started.html#activate-mise).

4. Install the CLI tools that the template needs with `mise`:

    ```sh
    mise trust
    mise install
    ```

    If the tools do not install, unset the `GITHUB_TOKEN` environment variable and run the commands again.

    If a later command fails with `command not found` or `unknown command`, `mise` is not installed, not activated in your shell, or not configured correctly.

    `.mise/mise.lock` locks the tool downloads for Linux and macOS on amd64 and arm64. If your own platform is not one of these, the file also locks the downloads for it. If you also need musl (for example on Alpine) or Windows, add `linux-x64-musl`, `linux-arm64-musl` or `windows-x64` to `lockfile_platforms` in `.mise/config.toml`. Then run `mise lock` and commit both files.

5. Log out of the GitHub Container Registry. If you stay logged in, later steps can fail with authorization errors when they use the public registry:

    ```sh
    docker logout ghcr.io
    helm registry logout ghcr.io
    ```

### Stage 4: Cloudflare configuration

> [!TIP]
> If the cluster is internal only, skip this stage. In `cluster.toml`, keep the `cloudflare` add-on disabled and leave `gateways.external` empty. You then need no Cloudflare account, no API token and no `cloudflare-tunnel.json`. Nothing is open to the internet, and your apps are available on your LAN through the internal gateway. A self-signed certificate authority (CA) in the cluster issues the wildcard certificate, not Let's Encrypt.

> [!TIP]
> If the cluster is public but uses another DNS host, skip this stage. Keep the `cloudflare` add-on disabled, but set `gateways.external`. On your router, forward TCP port 443 to the `gateways.external` IP. Port 80 is optional. Point `external.<domain>` at your WAN address. Create the DNS records for each app yourself, for example a `*.<domain>` CNAME to `external.<domain>`.
>
> The wildcard certificate then comes from the CA in the cluster. Public clients and Git webhooks do not trust that CA, so `webhook_provider` defaults to `"none"`. For a trusted certificate, bring your own ClusterIssuer and set `cluster_issuer` under `[certs]`. `cluster.sample.toml` describes how.

This stage prepares the `cloudflare` [add-on](#add-ons). You enable it in `cluster.toml` in the next stage:

```toml
[addons.cloudflare]
enabled = true
token = "<your API token>"
tunnel = true
```

1. Create a Cloudflare API token for cloudflared and external-dns. Read the official [documentation](https://developers.cloudflare.com/fundamentals/api/get-started/create-token/) and do the steps below:

    - Click the blue `Use template` button for the `Edit zone DNS` template.
    - Name the token `kubernetes`.
    - Under `Permissions`, click `+ Add More`. Add the permissions `Zone - DNS - Edit` and `Account - Cloudflare Tunnel - Read`.
    - Limit the permissions to a specific account, zone, or both. Then click `Continue to Summary` and `Create Token`.
    - Keep the token in a safe place. You need it in the next stage.

2. Create the Cloudflare Tunnel:

    ```sh
    cloudflared tunnel login
    cloudflared tunnel create --credentials-file cloudflare-tunnel.json kubernetes
    ```

    If you want port forwarding and not a tunnel, skip this step. Leave `tunnel = true` out of `[addons.cloudflare]` in `cluster.toml`. You then need no `cloudflare-tunnel.json`.

    On your router, forward TCP port 443 to the address of the external gateway. Port 80 is optional. That address is the `gateways.external` IP. If the gateway uses `load_balancer_class = "io.cilium/node"`, the address is a node IP. If `cilium.announce` is `"bgp"` or `"none"`, your router must route that address to the nodes. Create an `external.<domain>` DNS record that points at your WAN address, as an A record or as a CNAME to a DDNS hostname. The add-on still publishes the records for each app.

### Stage 5: Cluster configuration

1. Make the configuration files from the sample files:

    ```sh
    mise run init
    ```

2. Fill in `cluster.toml`. The comments in the file tell you what each value does. Editors with TOML schema support read the `#:schema` directive at the top of the file. They then complete values and show errors as you type. Two examples are Even Better TOML in VS Code and taplo in Neovim.

3. Render the Kubernetes and Talos configuration files. If an error occurs, read it and correct your configuration files.

    To make sure that every file that the template needs is present, run `mise doctor project`.

    ```sh
    mise run configure
    ```

4. Push your changes to Git. Before you push, make sure that SOPS encrypted all the `./bootstrap/**/*.sops.*`, `./kubernetes/**/*.sops.*` and `./talos/secrets.sops.yaml` files.

    ```sh
    git add -A
    git commit -m "chore: initial commit :rocket:"
    git push
    ```

> [!TIP]
> If your repository is private (an `ssh://` URL in `cluster.toml`), Flux needs a deploy key. Add the public key from `deploy.key.pub` as a deploy key in the repository settings. On GitHub, use `Settings/Deploy keys`. On GitLab, use `Settings/Repository/Deploy keys`. On Gitea and Forgejo, use `Settings/Deploy keys`. The key gives Flux read access to your repository.

### Stage 6: Bootstrap Talos, Kubernetes, and Flux

> [!WARNING]
> Do not stop this step, for example with <kbd>Ctrl</kbd> + <kbd>C</kbd>. If it stops, you will probably have to [reset the cluster](#-reset) before you try again.
>
> The setup can take more than 10 minutes. During that time, you see errors such as "couldn't get current server API group list" and "error: no matching resources found". 'Ready' stays "False", because no CNI (the network plugin for pods) is deployed yet. This is normal.

1. Install Talos:

    ```sh
    mise run //bootstrap:talos
    ```

2. Install cilium, coredns, cert-manager and flux, and sync the cluster to the state of the repository:

    ```sh
    mise run //bootstrap:apps
    ```

3. Watch the rollout of your cluster:

    ```sh
    kubectl get pods --all-namespaces --watch
    ```

## 📣 Post installation

### ✅ Verifications

1. Make sure that Cilium is healthy:

    ```sh
    kubectl -n kube-system exec ds/cilium --container cilium-agent -- cilium status
    ```

2. Make sure that Flux is healthy, and that the Flux resources are up to date and ready. To make Flux sync the state of your Git repository now, run `mise run //kubernetes:reconcile`.

    ```sh
    flux check
    flux get sources git flux-system
    flux get ks -A
    flux get hr -A
    ```

3. Make sure that you can connect to the internal and external gateways on TCP port 443. Replace the placeholder variables with your values:

    ```sh
    nmap -Pn -n -p 443 ${gateways_internal} ${gateways_external} -vv
    ```

4. Make sure that `echo` resolves to `${gateways_external}`. If `gateways.external` is empty, `echo` must resolve to `${gateways_internal}`. Replace the placeholder variables with your values:

    ```sh
    dig @${dns_server} echo.${domain_name}
    ```

    `${dns_server}` is the `gateway` address of the `k8s-gateway` add-on. With the `unifi-dns` add-on, it is your UniFi controller. With the `pihole-dns` add-on, it is your Pi-hole. If you enabled none of these add-ons, first create the record on your home DNS server (see [Home DNS](#-home-dns)), and use that server.

5. Make sure that the wildcard `Certificate` is ready:

    ```sh
    kubectl -n network describe certificates
    ```

### 🌐 Public DNS

If `gateways.external` is not set, this section does not apply. There is then no `envoy-external` gateway and no public DNS. `echo` then uses `envoy-internal` and resolves only through [Home DNS](#-home-dns). The template also skips `flux-webhook`, unless you set `webhook_provider` yourself, for example for a Git host on your LAN.

> [!TIP]
> To make an application public on the internet, use the `envoy-external` gateway on its `HTTPRoutes`. After you set up split DNS, these applications are also available on your private network.

With the `cloudflare` [add-on](#add-ons), the `cloudflare-dns` application ([external-dns](https://github.com/kubernetes-sigs/external-dns)) in the `network` namespace creates the public DNS records. Without the add-on, you create them at your DNS host. By default, only `echo` and `flux-webhook` are reachable from the public internet. If `webhook_provider = "none"`, `flux-webhook` is not reachable. To make more applications public, set the correct gateway, as the HelmRelease for `echo` does.

### 🏠 Home DNS

> [!TIP]
> To keep an application private to your network, use the `envoy-internal` gateway on its `HTTPRoutes`. If internal DNS resolution does not work, read [this](https://github.com/onedr0p/cluster-template/discussions/719) GitHub discussion.

Devices on your network resolve the hostnames of your applications through an [add-on](#add-ons). You cannot enable `k8s-gateway` together with `unifi-dns` or `pihole-dns`. If you enable none of them, create the DNS records on your home DNS server yourself.

- `k8s-gateway`: `k8s_gateway` resolves the names of external Kubernetes resources, that is, the points of entry to the cluster. It answers each device that uses your home DNS server. For this, configure your home DNS server to forward the DNS queries for `${domain_name}` to the `gateway` address of the add-on. Normally, it forwards them to its upstream DNS servers. This is a form of split DNS, where one name resolves differently inside your network. Other names for it are split-horizon DNS and conditional forwarding.
- `unifi-dns` or `pihole-dns`: [external-dns](https://github.com/kubernetes-sigs/external-dns) writes the records to your UniFi controller or your Pi-hole. If that device is your home DNS server, it needs no other configuration.

### 🪝 Git Webhook

By default, Flux looks for changes in your Git repository at a fixed interval. To make Flux reconcile on each `git push`, configure your Git provider to send `push` events to Flux.

If you do not want a webhook, or your Git provider cannot reach the cluster, set `webhook_provider = "none"` in `cluster.toml` and skip this section. Flux then continues to poll at an interval. If `gateways.external` is empty, or if the wildcard certificate comes from the CA in the cluster, `webhook_provider` already defaults to `"none"`.

If your Git host is on your LAN and the cluster is internal only, set `webhook_provider` yourself. `envoy-internal` then serves `flux-webhook`, and the Git host must resolve it through [Home DNS](#-home-dns). When the internal CA of the cluster issues the wildcard certificate, the Git host must also trust that CA. Self-hosted Gitea and Forgejo block private addresses by default, so add `flux-webhook.<domain>` to `[webhook] ALLOWED_HOST_LIST` for them. For self-managed GitLab, allow `flux-webhook.<domain>` under Admin > Settings > Network > Outbound requests.

1. Get the webhook path. It looks like `/hook/12ebd1e363c641dc3c2e430ecf3cee2b3c7a5ac9e1234506f6f5f3ce1230e123`.

    ```sh
    kubectl -n flux-system get receiver flux-webhook --output=jsonpath='{.status.webhookPath}'
    ```

2. Add the webhook path to the end of the URL:

    ```text
    https://flux-webhook.${domain_name}/hook/12ebd1e363c641dc3c2e430ecf3cee2b3c7a5ac9e1234506f6f5f3ce1230e123
    ```

3. In your repository settings, add a webhook with that URL and the secret token from `flux-webhook-token.txt`:

    - GitHub: under "Settings/Webhooks", click "Add webhook". Fill in the webhook URL and paste the token as the secret. Set the content type to `application/json`, choose "Just the push event", and save.
    - GitLab: under "Settings/Webhooks", fill in the webhook URL and paste the token as the secret token. Select the push events trigger, and save. Also set `webhook_provider = "gitlab"` in `cluster.toml`.
    - Gitea and Forgejo: under "Settings/Webhooks", add a Gitea or Forgejo webhook with the webhook URL, the method `POST` and the content type `application/json`. Paste the token as the secret, select push events as the trigger, and save. Use `webhook_provider = "github"`, because these providers copy the format of GitHub webhooks. On internal-only clusters, the default is `"none"`, so set it yourself.

### 🤖 Renovate

[Renovate](https://www.mend.io/renovate) updates your dependencies. It scans your repository and opens pull requests (PRs) for dependencies that are out of date, for example Helm charts, container images and GitHub Actions. When you merge a PR, Flux usually applies the update to your cluster.

To enable Renovate on GitHub, go to its [GitHub app page](https://github.com/apps/renovate), click 'Configure' and select your repository. On other Git providers, you can [self-host Renovate](https://docs.renovatebot.com/getting-started/running/#self-hosting-renovate). It then needs a `GITHUB_COM_TOKEN` to get the shared preset in `.renovaterc.json5`. Renovate creates a "Dependency Dashboard" issue in your repository, which shows the status of all updates. The dashboard has checkboxes. With them, you can run a scheduled update earlier. You can also try again an update PR that you closed without a merge.

The base Renovate configuration is in [.renovaterc.json5](.renovaterc.json5). By default, Renovate opens PRs every weekend. To change the schedule, read the [schedule presets](https://docs.renovatebot.com/presets-schedule). To make Renovate open PRs immediately, remove the schedule.

### 🧹 Tidy up

When your cluster is fully configured and you no longer need `mise run configure`, clean up the repository. The tidy task moves the [template](./template) directory and the other files of the templating process to `.private/`, which Git ignores. This removes the files of the upstream template that you no longer need. It also stops the "duplicate registry" warnings from Renovate.

1. Tidy up your repository:

    ```sh
    mise run //template:tidy
    ```

2. Push your changes to Git:

    ```sh
    git add -A
    git commit -m "chore: tidy up :broom:"
    git push
    ```

### 🔒 Optional hardening

These Talos features are off by default, because they need more network access or can break workloads. Each feature is a patch that you add yourself, as [Adding your own Talos patches](#-adding-your-own-talos-patches) describes. Roll it out one node at a time with `mise run //talos:apply-node <node>`.

<details>
<summary>Image signature verification</summary>

Talos can verify the [cosign](https://docs.sigstore.dev/cosign/) signature of each image that it pulls. This includes its own images and the images of your workloads. The policy below is the base policy from the [image signature verification guide](https://docs.siderolabs.com/talos/v1.14/security/verifying-image-signatures) of Talos. It verifies the images from `registry.k8s.io`, `ghcr.io/siderolabs` and `factory.talos.dev` that the nodes of this template pull. These include the control plane, etcd, kubelet, pause and installer images. Talos still pulls images from other registries without verification.

> [!WARNING]
> Do not use keyless verification on air-gapped clusters. It needs every node to reach the TUF repository of Sigstore on the internet.
>
> Unsigned images from these three registries fail to pull, for example `registry.k8s.io/e2e-test-images/*`. To pull them, add a `skip: true` rule for them.

```yaml
# talos/all/99-image-verification.yaml
---
apiVersion: v1alpha1
kind: ImageVerificationConfig
rules:
    - image: registry.k8s.io/*
      keyless:
          issuer: https://accounts.google.com
          subject: krel-trust@k8s-releng-prod.iam.gserviceaccount.com
    - image: ghcr.io/siderolabs/*
      keyless:
          issuer: https://accounts.google.com
          subjectRegex: '(@siderolabs\.com$|^releasemgr-svc@talos-production\.iam\.gserviceaccount\.com$)'
    - image: factory.talos.dev/*
      keyless:
          issuer: https://accounts.google.com
          subject: image-factory-signing@talos-production.iam.gserviceaccount.com
```

Talos verifies the signature of an image only during the pull. It does not verify the images that are already on a node again. New images get a `talos.dev/verified` label. To see the label, run `talosctl image ls` for workloads and `talosctl image ls --namespace system` for Talos. To reject every image that no rule matches, add a last `- image: "*"` rule with `deny: true`. The [`ImageVerificationConfig` reference](https://docs.siderolabs.com/talos/v1.14/reference/configuration/security/imageverificationconfig) lists all options.

</details>

## 🛠️ Talos and Kubernetes Maintenance

To list every task, including the `//bootstrap`, `//kubernetes` and `//talos` tasks, run `mise tasks --all`.

### ⚙️ Updating Talos node configuration

> [!TIP]
> First, put your changes in `topf.yaml` and in the patches. Some changes need a Talos upgrade in addition to the apply.

```sh
# Preview the rendered machine configs (optional)
mise run //talos:render
# Apply the config to the node
mise run //talos:apply-node <node>
# e.g. mise run //talos:apply-node k8s-0
```

> [!WARNING]
> Do not run `mise run //bootstrap:talos` again to roll out configuration changes. On a running cluster, it applies them to every node with no diff and no prompt. It also does not wait until each control plane node is stable.

### 🧩 Adding your own Talos patches

[topf](https://postfinance.github.io/topf/main/configuration-model/) merges every patch in these directories under `talos/`, in this order:

- `all/`: every node
- `control-plane/` or `worker/`: nodes with that role
- `node/<hostname>/`: a single node

In each directory, topf merges the files in alphabetical order. A later patch overrides an earlier one.

Files that end in `.yaml` are strategic merge patches. Files that end in `.yaml.tpl` are Go templates, which can read `data:` from `topf.yaml` (`.Data.<key>`, `.Node.Data.<key>`). topf decrypts SOPS-encrypted files automatically, and it skips files that contain only comments.

> [!IMPORTANT]
> `mise run configure` overwrites the files that it renders, including `topf.yaml`. It does not change the files that you add. Give your patches names that the template does not use, for example with a `99-` prefix. After `mise run //template:tidy`, nothing is rendered again.

```yaml
# talos/all/99-local-sysctls.yaml
---
apiVersion: v1alpha1
kind: SysctlConfig
params:
    vm.max_map_count: "262144"
```

`mise run configure` renders the configuration of every node. It fails on an invalid patch or machine configuration. To see the changes, run `mise run //talos:diff`. Then apply them as shown [above](#️-updating-talos-node-configuration).

### ⬆️ Updating Talos and Kubernetes versions

[tuppr](https://github.com/home-operations/tuppr) upgrades Talos and Kubernetes from inside the cluster. It upgrades one node at a time and checks the health of each node before it continues. The target versions are in `kubernetes/apps/tuppr-system/tuppr/upgrades/`: `talosupgrade.yaml` for Talos and `kubernetesupgrade.yaml` for Kubernetes. Renovate changes each version in that directory and in `topf.yaml` in the same PR. When you merge the PR, Flux applies the new version and tuppr rolls it out.

```sh
# Show the phase of each upgrade
kubectl get talosupgrade,kubernetesupgrade
```

> [!IMPORTANT]
> Keep `talosVersion` and `kubernetesVersion` in `topf.yaml` the same as the versions in tuppr's files. `//talos:apply` and `//talos:apply-node` write `kubernetesVersion` from `topf.yaml` into the machine configurations, without tuppr's version skew and health checks. After a Kubernetes version change, wait until the `KubernetesUpgrade` phase is `Completed` before you apply a configuration.

To upgrade by hand, first suspend both upgrades. tuppr moves every node to the versions in its resources, and that can be a downgrade.

```sh
kubectl annotate talosupgrade talos tuppr.home-operations.com/suspend="true"
kubectl annotate kubernetesupgrade kubernetes tuppr.home-operations.com/suspend="true"
```

```sh
# Upgrade talos on a node
mise run //talos:upgrade-node <node>
# e.g. mise run //talos:upgrade-node k8s-0
```

```sh
# Upgrade cluster to a newer Kubernetes version
mise run //talos:upgrade-k8s
```

Then set the new versions in `topf.yaml` and in tuppr's files, and push the change. After Flux applies it, resume both upgrades:

```sh
kubectl annotate talosupgrade talos tuppr.home-operations.com/suspend-
kubectl annotate kubernetesupgrade kubernetes tuppr.home-operations.com/suspend-
```

### ➕ Adding a node to your cluster

You can add nodes to run more workloads, to make the cluster more reliable, or both. Use an odd number of control plane nodes, because etcd needs a quorum (a majority of members that agree).

You do not have to bootstrap the cluster again to add nodes. Do these steps:

1. Prepare the new node as in [Stage 2: Machine Preparation](#stage-2-machine-preparation). Boot it into maintenance mode, where Talos waits for a machine configuration.

2. While the node is in maintenance mode, get its disk and MAC address information:

    ```sh
    talosctl get disks -n <ip> --insecure
    talosctl get links -n <ip> --insecure
    ```

3. Add a `[[nodes]]` entry for the new node to `cluster.toml`, with the disk and MAC address from step 2. Then render again:

    ```sh
    mise run configure
    ```

    After `mise run //template:tidy`, there is no `cluster.toml`. Instead, read the [topf](https://postfinance.github.io/topf/) documentation, and add the node to `talos/topf.yaml` and to any `node/<hostname>/` patches yourself.

4. Apply the configuration:

    ```sh
    # Preview the rendered machine configs (optional)
    mise run //talos:render

    # Apply the configuration to the node
    mise run //talos:apply-node <node>
    # e.g. mise run //talos:apply-node k8s-3
    ```

The node joins the cluster automatically. When it is ready, Kubernetes schedules workloads on it.

### 💾 Backing up etcd

etcd holds the full state of the cluster. With one control-plane node, there is no other copy. Before you make risky changes, take a snapshot:

```sh
mise run //talos:etcd-snapshot
# or write it elsewhere: mise run //talos:etcd-snapshot /path/to/etcd.snapshot
```

By default, snapshots go to `.private/etcd/`, which is not committed. They contain every Kubernetes Secret, encrypted with the key in `talos/secrets.sops.yaml`, so a restore needs that same file. To restore, follow the [disaster recovery guide](https://docs.siderolabs.com/talos/v1.14/build-and-extend-talos/cluster-operations-and-maintenance/disaster-recovery) of Talos (`talosctl bootstrap --recover-from`). Snapshots do not include the data of persistent volumes.

### 🔑 Renewing admin credentials

The admin certificates in `talos/talosconfig` and `kubeconfig` expire after one year. These tasks sign new ones locally with `talos/secrets.sops.yaml`. You can run them at any time, also after the certificates expired:

```sh
mise run //talos:talosconfig
mise run //talos:kubeconfig
```

### 💥 Reset

> [!CAUTION]
> Do not reset the cluster many times in a short period. DockerHub or Let's Encrypt can then rate-limit you.

To destroy your Kubernetes cluster, run the command below. It resets your nodes to maintenance mode. After that, `mise run //bootstrap:talos` can set up the cluster again.

```sh
mise run //talos:reset
```

To take one node out of a running cluster, run `mise run //talos:reset-node <node>`. It drains the node and removes it from etcd first. For the last control plane node or a broken cluster, add `--force` to skip these steps. Both tasks wipe only the `STATE` and `EPHEMERAL` partitions, so the installed Talos boots into maintenance mode again.

To bring one node back, run `mise run //talos:apply-node <node>`. `//bootstrap:talos` is only for a new cluster. If you reset the first control plane node but not the others, it does not run. A run in that state starts a second etcd cluster.

## 🐛 Debugging

Use these general steps to debug a problem with a resource or an application. For example, a workload or resource does not appear, or a pod started but is in the `CrashLoopBackOff` or `Pending` state. The steps do not fix the problem, because it can have many different causes.

1. Make sure that the Flux resources are up to date and ready. To make Flux sync the state of your Git repository now, run `mise run //kubernetes:reconcile`.

    ```sh
    flux get sources git -A
    flux get artifacts generators -A
    flux get sources external -A
    flux get ks -A
    flux get hr -A
    ```

2. Look for the pod of the workload:

    ```sh
    kubectl -n <namespace> get pods -o wide
    ```

3. If the pod exists, read its logs:

    ```sh
    kubectl -n <namespace> logs <pod-name> -f
    ```

4. If a resource exists, describe it to see its problems:

    ```sh
    kubectl -n <namespace> describe <resource> <name>
    ```

5. Read the events of the namespace:

    ```sh
    kubectl -n <namespace> get events --sort-by='.metadata.creationTimestamp'
    ```

Sometimes you must change your YAML manifests to correct a problem. Other times the cause is outside the cluster, for example the permissions on an NFS server. If you cannot find the cause, see [Support](#-support).

## ❔ What's next

This template uses many tools. If they are new to you, take time to learn how the components work together, and read their documentation. Do not use this cluster for production yet. Experiment, break things on purpose, and try to fix them. The sections below describe optional next steps.

### Add-ons

An add-on is an optional application. If you enable it, the template renders it and Flux installs it. If you do not enable it, the template does not render it. Each add-on has an `[addons.<name>]` table in `cluster.toml`. To enable an add-on, set `enabled = true` in its table and run `mise run configure`. Enable the add-ons that you want before you run `mise run //template:tidy`, because the template renders nothing after that task. The `configure` task does not delete files. If you disable an add-on, delete its rendered files yourself, for example `kubernetes/apps/kube-system/spegel`.

- Cloudflare (`[addons.cloudflare]`) issues the wildcard certificate from Let's Encrypt, unless `certs.cluster_issuer` names your own issuer. If `gateways.external` is set, [external-dns](https://github.com/kubernetes-sigs/external-dns) also publishes your public DNS records. With `tunnel = true`, [cloudflared](https://github.com/cloudflare/cloudflared) connects the external gateway to the internet. See [Stage 4](#stage-4-cloudflare-configuration).
- [spegel](https://github.com/spegel-org/spegel) (`[addons.spegel]`) mirrors container images between nodes.
- [descheduler](https://github.com/kubernetes-sigs/descheduler) (`[addons.descheduler]`) evicts pods that no longer fit their scheduling rules, and pods on busy nodes while other nodes are idle. The scheduler then places them again.
- [k8s_gateway](https://github.com/k8s-gateway/k8s_gateway) (`[addons.k8s-gateway]`) serves DNS for the hostnames of your `HTTPRoutes` from inside the cluster. See [Home DNS](#-home-dns).
- [external-dns](https://github.com/kubernetes-sigs/external-dns) for UniFi (`[addons.unifi-dns]`) writes the hostnames of your `HTTPRoutes` to the DNS of a UniFi controller. You cannot enable it together with `k8s-gateway`.
- [external-dns](https://github.com/kubernetes-sigs/external-dns) for Pi-hole (`[addons.pihole-dns]`) does the same for a Pi-hole. You cannot enable it together with `k8s-gateway`.

Each add-on is one directory in `template/addons`. The applications in its `config/kubernetes/apps` directory render on top of `template/config`. An optional `addon.py` file adds fields to the `cluster.toml` table, or names the add-ons that this add-on requires or conflicts with. The file can also skip some applications of the add-on, or name the cluster issuer that the add-on provides. It can also reject a `cluster.toml` that the add-on cannot work with. If a required add-on is not enabled, or two enabled add-ons conflict, `mise run configure` fails and names them. After you add an add-on or change its fields, run `mise run //template:schema` and commit `cluster.schema.json`.

### Applications

When you add an application, copy an existing `ks.yaml` such as `kubernetes/apps/default/echo/ks.yaml`. Each Flux `Kustomization` must set `spec.patches`, even as `patches: []`, because Flux adds the `HelmRelease` defaults to this list. If one `Kustomization` omits it, the `flux-system` Kustomization fails to build and Flux does not apply changes under `kubernetes/apps`. The error is `add operation does not apply: doc is missing path: "/spec/patches/0": missing value`.

The `ArtifactGenerator` in `kubernetes/apps/flux-system/artifactgenerator.yaml` publishes one `ExternalArtifact` for each `kubernetes/apps/<namespace>/<app>` directory in the `<namespace>` namespace. Each artifact holds the application and a copy of `kubernetes/components`, so a commit only reconciles the applications whose files changed. `spec.path` and every file that it references must be inside the application directory or `kubernetes/components`.

In your `ks.yaml`, set `spec.sourceRef.name` to the application directory name, for example `echo` for `kubernetes/apps/default/echo`, and leave out `spec.sourceRef.namespace`. Name each application directory with lowercase letters, digits and `-` only. For example, a `_` in the name stops the `ArtifactGenerator`, and then no application gets updates.

If an application uses a CRD that another application adds in the same commit, its first apply can fail. Flux retries it after 2 minutes. The `flux-system` Kustomization sets this `retryInterval` on every `Kustomization` and replaces a value in your own `ks.yaml`.

### DNS

The `k8s-gateway`, `unifi-dns` and `pihole-dns` [add-ons](#add-ons) cover `k8s_gateway`, UniFi and Pi-hole. For another home DNS server, you can run your own [external-dns](https://github.com/kubernetes-sigs/external-dns) instance with a provider such as:

- [Adguard Home](https://github.com/muhlba91/external-dns-provider-adguard)
- [Bind](https://github.com/kubernetes-sigs/external-dns/blob/master/docs/tutorials/rfc2136.md)

### Secrets

SOPS works well for secrets in a GitOps workflow, where Git holds the state of the cluster. But if you rotate secrets, or keep one source of truth for your secrets, SOPS is difficult to use.

For these cases, look at [External Secrets](https://external-secrets.io/latest/). With it, an external provider manages your secrets, and you do not need SOPS. External Secrets supports many providers, from cloud services to self-hosted ones.

### Storage

If your workloads need persistent storage with replication, or with connections to NFS, SMB or iSCSI servers, look at these projects:

- [rook-ceph](https://github.com/rook/rook) / [longhorn](https://github.com/longhorn/longhorn) / [openebs](https://github.com/openebs/openebs)
- [democratic-csi](https://github.com/democratic-csi/democratic-csi)
- [csi-driver-nfs](https://github.com/kubernetes-csi/csi-driver-nfs) / [csi-driver-smb](https://github.com/kubernetes-csi/csi-driver-smb)
- [synology-csi](https://github.com/SynologyOpenSource/synology-csi)
- [truenas-csi](https://github.com/truenas/truenas-csi) / [tns-csi](https://github.com/fenio/tns-csi)

### Community Repositories

Community member [@whazor](https://github.com/whazor) created [Kubesearch](https://kubesearch.dev). With it, you can search the Flux HelmReleases in GitHub and GitLab repositories that have the `kubesearch` topic.

## 🙋 Support

- Post in the GitHub [Discussions](https://github.com/onedr0p/cluster-template/discussions) of this repository.
- Start a thread in the `#support` or `#cluster-template` channels in the [Home Operations](https://discord.gg/home-operations) Discord server.

## 📺 Media

Watch the videos below. If they help you, like them and subscribe to the channel.

<a href="https://youtube.com/watch?v=aeUKOpeoiUs">
  <img src="https://github.com/user-attachments/assets/2dab1c6f-7b27-4b94-a7ad-a6d9c5b17c78" alt="Youtube Video" width="300">
</a>
&nbsp;&nbsp;
<a href="https://youtube.com/watch?v=hoi2GzvJUXM">
  <img src="https://github.com/user-attachments/assets/5b939b90-0019-4515-b90c-321ffe7448cf" alt="Youtube Video" width="300">
</a>

## 🙌 Related Projects

If this template does not fit your needs, look at these projects:

- [ajaykumar4/cluster-template](https://github.com/ajaykumar4/cluster-template) - _A template for deploying a Talos Kubernetes cluster including Argo for GitOps_
- [mitchross/k3s-argocd-starter](https://github.com/mitchross/k3s-argocd-starter) - starter kit for k3s, argocd
- [ricsanfre/pi-cluster](https://github.com/ricsanfre/pi-cluster) - _Pi Kubernetes Cluster. Homelab kubernetes cluster automated with Ansible and FluxCD_
- [techno-tim/k3s-ansible](https://github.com/techno-tim/k3s-ansible) - _The easiest way to bootstrap a self-hosted High Availability Kubernetes cluster. A fully automated HA k3s etcd install with kube-vip, MetalLB, and more. Build. Destroy. Repeat._

## 🤝 Thanks

Thank you to all the contributors, sponsors and other people who helped with this project.
