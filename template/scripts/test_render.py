"""Tests for the output rendered from the cluster.toml in the repo root.

Render the tree first:
    mise run configure
    mise run //talos:render
    mise run //template:test-render
"""

import tomllib
from functools import cache
from ipaddress import ip_network
from pathlib import Path

import pytest
import yaml
from addons import apps
from validate import ADDONS, load

REPO_ROOT = Path(__file__).parents[2]
CONFIG_FILE = REPO_ROOT / "cluster.toml"

# A clean checkout has no cluster.toml; the E2E job always creates one first.
pytestmark = pytest.mark.skipif(not CONFIG_FILE.exists(), reason="no cluster.toml to render from")


# cluster.toml and the machine configs hold secrets, and pytest prints the
# arguments of a failing test, so tests call these instead of taking fixtures.
@cache
def config() -> dict:
    return load(str(CONFIG_FILE))


# The documents of one kind in a rendered file. PyYAML quotes the source in
# its errors for a string, but not for a stream.
def documents(path: str, kind: str) -> list[dict]:
    with (REPO_ROOT / path).open() as stream:
        return [doc for doc in yaml.safe_load_all(stream) if doc.get("kind") == kind]


def machine_config(node: dict, kind: str) -> list[dict]:
    return documents(f"talos/rendered/{node['name']}.yaml", kind)


# Controllers announce kubernetes.api.address as a Layer 2 VIP unless
# kubernetes.api.vip = false.
def test_api_vip_announced_by_controllers_only():
    api = config()["kubernetes"]["api"]
    for node in config()["nodes"]:
        vips = [doc["name"] for doc in machine_config(node, "Layer2VIPConfig")]
        assert vips == ([api["address"]] if api["vip"] and node["controller"] else []), node["name"]


# Talos points the kubelet at the 10th Service IP unless clusterDNS is set,
# and it appends to list fields, so clusterDNS is only rendered when CoreDNS
# uses another address. That default is derived here independently of
# validate.py on purpose.
def test_kubelet_cluster_dns_matches_coredns_service():
    (release,) = documents("kubernetes/apps/kube-system/coredns/app/helmrelease.yaml", "HelmRelease")
    coredns = release["spec"]["values"]["service"]["clusterIP"]
    for node in config()["nodes"]:
        (network,) = machine_config(node, "KubeNetworkConfig")
        (kubelet,) = machine_config(node, "KubeletConfig")
        default = str(ip_network(network["serviceSubnets"][0])[10])
        assert kubelet.get("clusterDNS", []) == ([] if coredns == default else [coredns]), node["name"]


# A Git host reaches the webhook through envoy-external, which only exists
# with gateways.external; an internal-only cluster serves it on envoy-internal.
def test_flux_webhook_route_attaches_to_the_reachable_gateway():
    if config()["repository"]["webhook_provider"] == "none":
        pytest.skip("no webhook route without a webhook provider")
    (route,) = documents("kubernetes/apps/flux-system/flux-operator/instance/httproute.yaml", "HTTPRoute")
    gateways = documents("kubernetes/apps/network/envoy-gateway/app/envoy.yaml", "Gateway")
    expected = "envoy-external" if config()["gateways"]["external"] else "envoy-internal"
    assert [ref["name"] for ref in route["spec"]["parentRefs"]] == [expected]
    assert expected in [gateway["metadata"]["name"] for gateway in gateways]


def test_flux_webhook_receiver_accepts_push_events():
    provider = config()["repository"]["webhook_provider"]
    if provider == "none":
        pytest.skip("no receiver without a webhook provider")
    (receiver,) = documents("kubernetes/apps/flux-system/flux-operator/instance/receiver.yaml", "Receiver")
    expected = {"github": ["ping", "push"], "gitlab": ["Push Hook", "Tag Push Hook"]}.get(provider, [])
    assert receiver["spec"]["type"] == provider
    assert receiver["spec"].get("events", []) == expected


# Only ssh:// repositories authenticate with the deploy key: the Secret is
# rendered, apps-secrets applies it and flux-instance pulls with it. The
# scheme is read from the URL here independently of validate.py on purpose.
def test_deploy_key_follows_the_repository_scheme():
    ssh = config()["repository"]["url"].startswith("ssh://")
    tasks = tomllib.loads((REPO_ROOT / "bootstrap/mise.toml").read_text())["tasks"]
    applied = [line.strip(" \\") for line in tasks["apps-secrets"]["run"].splitlines()]
    (release,) = documents("kubernetes/apps/flux-system/flux-operator/instance/helmrelease.yaml", "HelmRelease")
    assert (REPO_ROOT / "bootstrap/deploy-key.sops.yaml").exists() == ssh
    assert ("deploy-key.sops.yaml" in applied) == ssh
    assert release["spec"]["values"]["instance"]["sync"].get("pullSecret") == ("deploy-key" if ssh else None)


# The issuer of an add-on or of the user lives in a Kustomization that
# depends on cert-manager, so cert-manager's health check can only name the
# internal CA. The issuer is derived here independently of validate.py on
# purpose.
def test_wildcard_certificate_issuer():
    custom = config()["certs"]["cluster_issuer"]
    addon = "letsencrypt-production" if config()["addons"]["cloudflare"]["enabled"] else None
    rendered = [
        doc["metadata"]["name"]
        for path in sorted(REPO_ROOT.glob("kubernetes/apps/cert-manager/*/app/clusterissuer.yaml"))
        for doc in documents(str(path.relative_to(REPO_ROOT)), "ClusterIssuer")
    ]
    (kustomization,) = documents("kubernetes/apps/cert-manager/cert-manager/ks.yaml", "Kustomization")
    checked = [check["name"] for check in kustomization["spec"]["healthChecks"] if check["kind"] == "ClusterIssuer"]
    (certificate,) = documents("kubernetes/apps/network/envoy-gateway/app/certificate.yaml", "Certificate")
    assert checked == ["internal-ca"]
    assert "internal-ca" in rendered
    assert certificate["spec"]["issuerRef"]["name"] == (custom or addon or "internal-ca")
    assert addon is None or addon in rendered


# Renovate bumps these with topf.yaml in one PR. An apply writes topf.yaml's
# kubernetesVersion into the machine configs and tuppr moves nodes to its own
# versions, so a mismatch rolls the cluster back and forth.
def test_tuppr_versions_match_topf():
    topf = yaml.safe_load((REPO_ROOT / "talos/topf.yaml").read_text())
    upgrades = "kubernetes/apps/tuppr-system/tuppr/upgrades"
    (talos,) = documents(f"{upgrades}/talosupgrade.yaml", "TalosUpgrade")
    (kubernetes,) = documents(f"{upgrades}/kubernetesupgrade.yaml", "KubernetesUpgrade")
    assert talos["spec"]["talos"]["version"] == topf["talosVersion"]
    assert kubernetes["spec"]["kubernetes"]["version"] == topf["kubernetesVersion"]


def is_rendered(namespace: str, app: str) -> bool:
    (kustomization,) = documents(f"kubernetes/apps/{namespace}/kustomization.yaml", "Kustomization")
    listed = f"./{app}/ks.yaml" in kustomization["resources"]
    assert (REPO_ROOT / f"kubernetes/apps/{namespace}/{app}/ks.yaml").exists() == listed
    return listed


@pytest.mark.parametrize("name", ADDONS)
def test_addon_rendered_only_when_enabled(name: str):
    selected = config()["addon_apps"] if config()["addons"][name]["enabled"] else {}
    for namespace, app in apps(name):
        assert is_rendered(namespace, app) == (app in selected.get(namespace, [])), app


# cloudflare-dns only publishes the routes of envoy-external. These are
# derived here independently of the add-on on purpose.
def test_cloudflare_addon_apps():
    addon = config()["addons"]["cloudflare"]
    external = bool(config()["gateways"]["external"])
    assert is_rendered("cert-manager", "cloudflare-issuer") == addon["enabled"]
    assert is_rendered("network", "cloudflare-dns") == (addon["enabled"] and external)
    assert is_rendered("network", "cloudflare-tunnel") == (addon["enabled"] and addon["tunnel"])


# Pi-hole has no ownership records, so with policy sync ExternalDNS would
# delete the records the user keeps in Pi-hole.
def test_pihole_dns_addon_never_syncs():
    addon = config()["addons"]["pihole-dns"]
    if not addon["enabled"]:
        pytest.skip("the pihole-dns add-on is disabled")
    (release,) = documents("kubernetes/apps/network/pihole-dns/app/helmrelease.yaml", "HelmRelease")
    values = release["spec"]["values"]
    assert (values["provider"]["name"], values["registry"], values["policy"]) == ("pihole", "noop", "upsert-only")
    assert f"--pihole-server={addon['url']}" in values["extraArgs"]


# As base64 data: stringData would let Flux expand a '$' in the secret.
@pytest.mark.parametrize(
    ("name", "app"),
    [
        ("unifi-dns", "network/unifi-dns"),
        ("pihole-dns", "network/pihole-dns"),
        ("cloudflare", "cert-manager/cloudflare-issuer"),
    ],
)
def test_addon_secret_is_base64(name: str, app: str):
    if not config()["addons"][name]["enabled"]:
        pytest.skip(f"the {name} add-on is disabled")
    (secret,) = documents(f"kubernetes/apps/{app}/app/secret.sops.yaml", "Secret")
    assert "stringData" not in secret


# The parsed YAML holds exactly the configured strings; a kernel module named
# like a number must stay a string.
def test_cluster_toml_strings_rendered_verbatim():
    repository = config()["repository"]
    (release,) = documents("kubernetes/apps/flux-system/flux-operator/instance/helmrelease.yaml", "HelmRelease")
    sync = release["spec"]["values"]["instance"]["sync"]
    assert (sync["url"], sync["ref"]) == (repository["url"], f"refs/heads/{repository['branch']}")
    for node in config()["nodes"]:
        modules = [doc["name"] for doc in machine_config(node, "KernelModuleConfig")]
        assert modules == node["kernel_modules"], node["name"]
