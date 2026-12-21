"""Unit tests for the cluster.toml validator.

Run from the repo root:
    uv run --locked pytest template/scripts/test_validate.py -q
"""

import base64
import json
import re
import tomllib
from ipaddress import IPv4Address
from pathlib import Path

import addons
import jinja2
import plugin
import pytest
import render
import yaml
from validate import (
    ADDONS,
    KNOWN_HOSTS,
    Config,
    ConfigError,
    load,
    parse,
    schema,
)

REPO_ROOT = Path(__file__).parents[2]
VALID = sorted((REPO_ROOT / ".github/template-tests/valid").glob("*.toml"))

# Rejections expressed as one override on a valid fixture:
# (fixture, dotted key, value, expected error). The value None removes the key.
REJECTIONS = {
    "bad-bgp-asn": ("public.toml", "cilium.bgp.router_asn", "4294967296", r"router_asn: '4294967296' must be in the range 1-4294967295"),
    "partial-bgp": ("public.toml", "cilium.bgp.node_asn", None, r"partially configured: set router_address, router_asn and node_asn together \(missing: node_asn\)"),
    "bad-mac-address": ("private.toml", "nodes.0.mac_address", "AABBCCDDEEFF", r"nodes\.0\.mac_address: String should match pattern"),
    "bad-repo-url": ("private.toml", "repository.url", "git@github.com:onedr0p/cluster-template.git", r"repository\.url: String should match pattern"),
    "duplicate-gateway-addrs": ("private.toml", "addons.k8s-gateway.gateway", "10.10.10.252", r"used by both gateways\.internal and addons\.k8s-gateway\.gateway"),
    "duplicate-node-names": ("private.toml", "nodes.1.name", "k8s-0", r"duplicate node name 'k8s-0' on nodes\[0\] and nodes\[1\]"),
    "gateway-node-collision": ("private.toml", "nodes.0.address", "10.10.10.252", r"used by both gateways\.internal and nodes\[0\]\.address"),
    "node-uses-gateway-addr": ("private.toml", "nodes.0.address", "10.10.10.1", r"used by both network\.default_gateway and nodes\[0\]\.address"),
    "node-addr-outside-cidr": ("private.toml", "nodes.0.address", "192.168.1.100", r"nodes\[0\]\.address 192\.168\.1\.100 is not inside node_cidr"),
    "missing-cloudflare-token": ("public.toml", "addons.cloudflare.token", None, r"addons\.cloudflare: token is required when the add-on is enabled"),
    "missing-schematic": ("private.toml", "nodes.0.schematic_id", None, r"nodes\[0\]\.schematic_id is required"),
    "non-canonical-cidr": ("private.toml", "network.node_cidr", "10.10.10.5/24", r"has host bits set; did you mean 10\.10\.10\.0/24"),
    "overlapping-cidrs": ("private.toml", "network.node_cidr", "10.42.0.0/16", r"node_cidr 10\.42\.0\.0/16 overlaps kubernetes\.pod_cidr 10\.42\.0\.0/16"),
    "nested-cidr-overlap": ("private.toml", "network.node_cidr", "10.42.128.0/17", r"node_cidr 10\.42\.128\.0/17 overlaps kubernetes\.pod_cidr 10\.42\.0\.0/16"),
    "tiny-svc-cidr": ("private.toml", "kubernetes.service_cidr", "10.43.0.0/29", r"coredns_address 10\.43\.0\.10 is not inside service_cidr 10\.43\.0\.0/29"),
    "invalid-cidr": ("private.toml", "network.node_cidr", "10.10.10.0/33", r"'10\.10\.10\.0/33' is not a valid IPv4 CIDR"),
    "node-cidr-without-prefix": ("private.toml", "network.node_cidr", "10.10.10.0", r"network\.node_cidr: '10\.10\.10\.0' has no prefix length, e\.g\. 10\.10\.10\.0/24"),
    "integer-cidr": ("private.toml", "network.node_cidr", 167772160, r"network\.node_cidr: '167772160' is not a valid IPv4 CIDR"),
    "default-gateway-outside-node-cidr": ("private.toml", "network.default_gateway", "10.10.11.1", r"default_gateway 10\.10\.11\.1 is not inside node_cidr 10\.10\.10\.0/24"),
    "api-addr-outside-node-cidr": ("private.toml", "kubernetes.api.address", "10.10.11.254", r"kubernetes\.api\.address 10\.10\.11\.254 is not inside node_cidr 10\.10\.10\.0/24"),
    "pod-svc-cidr-overlap": ("private.toml", "kubernetes.service_cidr", "10.42.0.0/16", r"kubernetes\.pod_cidr 10\.42\.0\.0/16 overlaps kubernetes\.service_cidr 10\.42\.0\.0/16"),
    "non-decimal-asn": ("public.toml", "cilium.bgp.node_asn", "AS64514", r"cilium\.bgp\.node_asn: 'AS64514' is not a decimal number"),
    "bool-vlan-tag": ("public.toml", "network.vlan_tag", True, r"network\.vlan_tag: expected a whole number, got true"),
    "float-vlan-tag": ("public.toml", "network.vlan_tag", 100.0, r"network\.vlan_tag: expected a whole number, got 100\.0"),
    "negative-vlan-tag": ("public.toml", "network.vlan_tag", -5, r"network\.vlan_tag: -5 must be in the range 1-4094"),
    "negative-string-vlan-tag": ("public.toml", "network.vlan_tag", "-5", r"network\.vlan_tag: '-5' is not a decimal number"),
    "zero-padded-zero-vlan-tag": ("public.toml", "network.vlan_tag", "0000", r"network\.vlan_tag: '0000' must be in the range 1-4094"),
    "huge-digit-string-vlan-tag": ("public.toml", "network.vlan_tag", "9" * 5000, r"network\.vlan_tag: '9+' must be in the range 1-4094"),
    "bool-asn": ("public.toml", "cilium.bgp.router_asn", True, r"cilium\.bgp\.router_asn: expected a whole number, got true"),
    "huge-digit-string-asn": ("public.toml", "cilium.bgp.node_asn", "0" * 5000 + "1" * 11, r"cilium\.bgp\.node_asn: '0+1+' must be in the range 1-4294967295"),
    "huge-zero-padded-zero-vlan-tag": ("public.toml", "network.vlan_tag", "0" * 5000, r"network\.vlan_tag: '0+' must be in the range 1-4094"),
    "bad-domain-name": ("private.toml", "domain.name", "Example.com", r"domain\.name: String should match pattern"),
    "bad-tls-san": ("public.toml", "kubernetes.api.tls_sans", ["not a hostname"], r"kubernetes\.api\.tls_sans\.0: 'not a hostname' is not a hostname or IPv4 address"),
    "numeric-tls-san": ("public.toml", "kubernetes.api.tls_sans", ["10.10.10.256"], r"kubernetes\.api\.tls_sans\.0: '10\.10\.10\.256' is not a hostname or IPv4 address"),
    "single-label-domain": ("private.toml", "domain.name", "example", r"domain\.name: String should match pattern"),
    "bad-idn-tld": ("private.toml", "domain.name", "example.xn--abc-", r"domain\.name: String should match pattern"),
    "bad-node-name": ("private.toml", "nodes.0.name", "k8s-0-", r"nodes\.0\.name: String should match pattern"),
    "mtu-too-small": ("private.toml", "nodes.0.mtu", 1449, r"nodes\.0\.mtu: Input should be greater than or equal to 1450"),
    "mtu-too-large": ("private.toml", "nodes.0.mtu", 9001, r"nodes\.0\.mtu: Input should be less than or equal to 9000"),
    "bad-schematic-id": ("private.toml", "nodes.0.schematic_id", "376567", r"nodes\.0\.schematic_id: String should match pattern"),
    "non-hex-schematic-id": ("private.toml", "talos.schematic_id", "z" * 64, r"talos\.schematic_id: String should match pattern '\^\[0-9a-f\]\{64\}\$'"),
    "domain-name-too-long": ("private.toml", "domain.name", ("a" * 63 + ".") * 3 + "a" * 35 + ".com", r"domain\.name: String should have at most 230 characters"),
    "whitespace-cloudflare-token": ("public.toml", "addons.cloudflare.token", " ", r"addons\.cloudflare: token is required when the add-on is enabled"),
    "empty-dns-servers": ("private.toml", "network.dns_servers", [], r"network\.dns_servers: List should have at least 1 item"),
    "empty-ntp-servers": ("private.toml", "network.ntp_servers", [], r"network\.ntp_servers: List should have at least 1 item"),
    "loopback-dns-server": ("private.toml", "network.dns_servers", ["1.1.1.1", "127.0.0.1"], r"network\.dns_servers\[1\] 127\.0\.0\.1 is not usable \(unspecified, loopback or multicast\)"),
    "multicast-ntp-server": ("private.toml", "network.ntp_servers", ["224.0.1.1"], r"network\.ntp_servers\[0\] 224\.0\.1\.1 is not usable"),
    "dns-server-is-k8s-gateway": ("private.toml", "network.dns_servers", ["10.10.10.253"], r"network\.dns_servers\[0\] 10\.10\.10\.253 is addons\.k8s-gateway\.gateway, which only answers once the cluster runs"),
    "ntp-server-is-external-gateway": ("private.toml", "network.ntp_servers", ["10.10.10.251"], r"network\.ntp_servers\[0\] 10\.10\.10\.251 is gateways\.external"),
    "dns-server-is-api-vip": ("private.toml", "network.dns_servers", ["10.10.10.254"], r"10\.10\.10\.254 is kubernetes\.api\.address, which only answers once the cluster runs"),
    "dns-server-in-svc-cidr": ("private.toml", "network.dns_servers", ["10.43.0.10"], r"network\.dns_servers\[0\] 10\.43\.0\.10 is inside kubernetes\.service_cidr 10\.43\.0\.0/16"),
    "duplicate-mac-address": ("private.toml", "nodes.1.mac_address", "00:00:00:00:00:00", r"duplicate node MAC address '00:00:00:00:00:00' on nodes\[0\] and nodes\[1\]"),
    "duplicate-mac-address-dashes": ("private.toml", "nodes.1.mac_address", "00-00-00-00-00-00", r"duplicate node MAC address '00:00:00:00:00:00' on nodes\[0\] and nodes\[1\]"),
    "empty-disk": ("private.toml", "nodes.0.disk", "", r"nodes\.0\.disk: String should have at least 1 character"),
    "disk-relative-dev-path": ("private.toml", "nodes.0.disk", "dev/nvme0n1", r"'dev/nvme0n1' is a relative path; did you mean '/dev/nvme0n1'\?"),
    "disk-relative-by-id": ("private.toml", "nodes.0.disk", "disk/by-id/nvme-x", r"did you mean '/dev/disk/by-id/nvme-x'\?"),
    "disk-relative-dot-path": ("private.toml", "nodes.0.disk", "./dev/nvme0n1", r"did you mean '/dev/nvme0n1'\?"),
    "api-addr-on-controller-without-opt-out": ("single-node.toml", "kubernetes.api.address", "10.10.10.100", r"kubernetes\.api\.address 10\.10\.10\.100 is a node address: .* set kubernetes\.api\.vip = false"),
    "api-addr-on-worker": ("private.toml", "kubernetes.api.address", "10.10.10.101", r"kubernetes\.api\.address 10\.10\.10\.101 is a node address"),
    "no-vip-with-unused-addr": ("single-node.toml", "kubernetes.api.vip", False, r"kubernetes\.api\.vip = false requires exactly one controller with kubernetes\.api\.address set to its address \(controllers: 10\.10\.10\.100\)"),
    "no-vip-with-several-controllers": ("multi-controller.toml", "kubernetes.api.vip", False, r"kubernetes\.api\.vip = false requires exactly one controller"),
    "node-network-address": ("private.toml", "nodes.0.address", "10.10.10.0", r"nodes\[0\]\.address 10\.10\.10\.0 is the network or broadcast address of node_cidr 10\.10\.10\.0/24"),
    "api-broadcast-address": ("private.toml", "kubernetes.api.address", "10.10.10.255", r"kubernetes\.api\.address 10\.10\.10\.255 is the network or broadcast address of node_cidr"),
    "coredns-on-api-service-ip": ("private.toml", "kubernetes.coredns_address", "10.43.0.1", r"coredns_address 10\.43\.0\.1 is reserved in service_cidr 10\.43\.0\.0/16"),
    "coredns-on-svc-broadcast": ("private.toml", "kubernetes.coredns_address", "10.43.255.255", r"coredns_address 10\.43\.255\.255 is reserved in service_cidr"),
    "bgp-gateway-in-pod-cidr": ("public.toml", "gateways.external", "10.42.0.5", r"gateways\.external 10\.42\.0\.5 is inside kubernetes\.pod_cidr 10\.42\.0\.0/16"),
    "bgp-gateway-in-svc-cidr": ("public.toml", "gateways.external", "10.43.0.10", r"gateways\.external 10\.43\.0\.10 is inside kubernetes\.service_cidr 10\.43\.0\.0/16"),
    "bgp-router-addr-collision": ("public.toml", "cilium.bgp.router_address", "10.10.10.254", r"address 10\.10\.10\.254 is used by both kubernetes\.api\.address and cilium\.bgp\.router_address"),
    "bgp-router-addr-node-collision": ("public.toml", "cilium.bgp.router_address", "10.10.10.100", r"address 10\.10\.10\.100 is used by both nodes\[0\]\.address and cilium\.bgp\.router_address"),
    "bgp-router-addr-in-pod-cidr": ("public.toml", "cilium.bgp.router_address", "10.42.0.1", r"cilium\.bgp\.router_address 10\.42\.0\.1 is inside kubernetes\.pod_cidr 10\.42\.0\.0/16"),
    "whitespace-branch": ("private.toml", "repository.branch", "  ", r"repository\.branch: String should have at least 1 character"),
    "bad-cluster-issuer": ("direct-custom-issuer.toml", "certs.cluster_issuer", "Acme_Production", r"certs\.cluster_issuer: String should match pattern"),
    "reserved-cluster-issuer": ("direct-custom-issuer.toml", "certs.cluster_issuer", "internal-ca", r"certs: cluster_issuer 'internal-ca' is reserved"),
    "reserved-addon-issuer": ("direct-custom-issuer.toml", "certs.cluster_issuer", "letsencrypt-production", r"certs: cluster_issuer 'letsencrypt-production' is reserved"),
    "ssh-port-unknown-host": ("private.toml", "repository.url", "ssh://git@git.example.com:2222/k8s/home-ops.git", r"known_hosts is required for ssh:// URLs to '\[git\.example\.com\]:2222'"),
    "ssh-custom-port-bundled-host": ("private.toml", "repository.url", "ssh://git@github.com:2222/onedr0p/cluster-template.git", r"known_hosts is required for ssh:// URLs to '\[github\.com\]:2222' \(host keys are only bundled for .* on port 22\)"),
    "known-hosts-wrong-port": ("selfhosted.toml", "repository.url", "ssh://git@git.example.com:2222/k8s/home-ops.git", r"known_hosts has no entry for '\[git\.example\.com\]:2222'; generate it with `ssh-keyscan -p 2222 git\.example\.com`"),
    "known-hosts-wrong-host": ("selfhosted.toml", "repository.url", "ssh://git@git2.example.com/k8s/home-ops.git", r"known_hosts has no entry for 'git2\.example\.com'; generate it with `ssh-keyscan git2\.example\.com`"),
    "known-hosts-junk": ("selfhosted.toml", "repository.known_hosts", "git.example.com", r"known_hosts line 'git\.example\.com' is not '<hosts> <key type> <key>'"),
    "known-hosts-junk-with-bundled-host": ("private.toml", "repository.known_hosts", "github.com ssh-ed25519", r"known_hosts line 'github\.com ssh-ed25519' is not"),
    "branch-with-quote": ("private.toml", "repository.branch", 'ma"in', r"repository\.branch: 'ma\"in' is not a valid git branch name"),
    "branch-with-substitution": ("private.toml", "repository.branch", "${BRANCH}", r"is not a valid git branch name"),
    "branch-with-dotdot": ("private.toml", "repository.branch", "main..dev", r"is not a valid git branch name"),
    "branch-lock-suffix": ("private.toml", "repository.branch", "main.lock", r"is not a valid git branch name"),
    "branch-full-ref": ("private.toml", "repository.branch", "refs/heads/main", r"repository\.branch: 'refs/heads/main' must be a branch name without the 'refs/heads/' prefix"),
    "repo-url-with-quote": ("public.toml", "repository.url", 'https://github.com/onedr0p/home-ops".git', r"repository\.url: .* must not contain whitespace, control characters, double quotes, backslashes or '\$'"),
    "repo-url-with-substitution": ("public.toml", "repository.url", "https://github.com/${OWNER}/home-ops.git", r"repository\.url: .* must not contain whitespace"),
    "encrypt-disk-without-secureboot": ("private.toml", "nodes.1.secureboot", False, r"nodes\.1: encrypt_disk requires secureboot: TPM disk encryption needs a SecureBoot image"),
    "repo-url-with-credentials": ("public.toml", "repository.url", "https://user:token@github.com/onedr0p/home-ops.git", r"url must not embed credentials"),
    "repo-url-with-token": ("public.toml", "repository.url", "https://token@github.com/onedr0p/home-ops.git", r"url must not embed credentials"),
    "repo-url-scp-style": ("public.toml", "repository.url", "ssh://git@github.com:onedr0p/home-ops.git", r"url host 'github\.com:onedr0p' must be a hostname with an optional numeric port"),
    "repo-url-empty-port": ("public.toml", "repository.url", "https://github.com:/onedr0p/home-ops.git", r"url host 'github\.com:'"),
    "repo-url-extra-user": ("public.toml", "repository.url", "ssh://git@user@github.com/onedr0p/home-ops.git", r"url host 'user@github\.com'"),
    "ebgp-router-outside-node-cidr": ("public.toml", "cilium.bgp.router_address", "10.10.1.1", r"cilium\.bgp\.router_address 10\.10\.1\.1 is not inside node_cidr 10\.10\.10\.0/24: an eBGP peer"),
    "pod-cidr-smaller-than-node-block": ("private.toml", "kubernetes.pod_cidr", "10.42.0.0/25", r"kubernetes\.pod_cidr 10\.42\.0\.0/25 is too small: each node gets a /24 from it, so 2 node\(s\) need at least a /23"),
    "pod-cidr-fewer-blocks-than-nodes": ("private.toml", "kubernetes.pod_cidr", "10.42.0.0/24", r"kubernetes\.pod_cidr 10\.42\.0\.0/24 is too small"),
    "bad-kernel-module": ("private.toml", "nodes.0.kernel_modules", ["nvidia]"], r"nodes\.0\.kernel_modules\.0: String should match pattern"),
    "duplicate-kernel-module": ("private.toml", "nodes.0.kernel_modules", ["nvidia", "nvidia"], r"kernel_modules must not contain duplicates"),
}


def config_from(fixture: str, **overrides) -> dict:
    raw = tomllib.loads((REPO_ROOT / ".github/template-tests/valid" / fixture).read_text())
    for dotted, value in overrides.items():
        target = raw
        *parents, leaf = dotted.split(".")
        for key in parents:
            target = target[int(key)] if isinstance(target, list) else target.setdefault(key, {})
        if value is None:
            target.pop(leaf, None)
        else:
            target[leaf] = value
    return raw


@pytest.mark.parametrize("fixture", VALID, ids=lambda p: p.stem)
def test_valid_fixture_accepted(fixture: Path):
    load(str(fixture))


def test_load_rejects_an_invalid_file(tmp_path: Path):
    text = (REPO_ROOT / ".github/template-tests/valid/single-node.toml").read_text()
    path = tmp_path / "cluster.toml"
    path.write_text(text.replace("controller = true", "controller = false"))
    with pytest.raises(ConfigError, match="at least one node must have controller = true"):
        load(str(path))


@pytest.mark.parametrize(("fixture", "key", "value", "reason"), REJECTIONS.values(), ids=REJECTIONS.keys())
def test_override_rejected(fixture: str, key: str, value, reason: str):
    parse(config_from(fixture))
    with pytest.raises(ConfigError, match=reason):
        parse(config_from(fixture, **{key: value}))


def test_deploy_key_pins_bundled_and_user_host_keys():
    entry = f"git.example.com {KNOWN_HOST_KEY}"
    repository = parse(config_from("private.toml", **{"repository.known_hosts": entry})).repository
    *bundled, last = repository.all_known_hosts.splitlines()
    assert last == entry
    assert {line.split()[0] for line in bundled} == set(KNOWN_HOSTS)
    assert parse(config_from("private.toml")).repository.all_known_hosts.splitlines() == bundled


def test_ssh_port_on_bundled_host_needs_no_known_hosts():
    raw = config_from("private.toml", **{"repository.url": "ssh://git@github.com:22/onedr0p/cluster-template.git"})
    assert parse(raw).repository.known_hosts == ""


KNOWN_HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


# Hashed hosts and patterns are accepted unchecked.
@pytest.mark.parametrize(
    "hosts",
    ["[git.example.com]:2222", "other.example.com,[git.example.com]:2222", "[*.example.com]:2222", "|1|c2FsdA==|aGFzaA=="],
)
def test_known_hosts_entry_for_custom_port_accepted(hosts: str):
    raw = config_from(
        "selfhosted.toml",
        **{
            "repository.url": "ssh://git@git.example.com:2222/k8s/home-ops.git",
            "repository.known_hosts": f"# comment\n\n{hosts} {KNOWN_HOST_KEY}\n",
        },
    )
    parse(raw)


def test_known_hosts_for_bundled_host_on_custom_port():
    raw = config_from(
        "private.toml",
        **{
            "repository.url": "ssh://git@github.com:2222/onedr0p/cluster-template.git",
            "repository.known_hosts": f"[github.com]:2222 {KNOWN_HOST_KEY}",
        },
    )
    parse(raw)


@pytest.mark.parametrize("branch", ["main", "feature/new-thing", "release-1.0", "renovate/flux-2.x", "user@dev"])
def test_branch_names_accepted(branch: str):
    assert parse(config_from("private.toml", **{"repository.branch": branch})).repository.branch == branch


def test_encrypt_disk_with_secureboot_accepted():
    node = parse(config_from("private.toml")).nodes[1]
    assert (node.secureboot, node.encrypt_disk) == (True, True)
    node = parse(config_from("private.toml", **{"nodes.1.encrypt_disk": False, "nodes.1.secureboot": False})).nodes[1]
    assert (node.secureboot, node.encrypt_disk) == (False, False)


def test_ibgp_router_may_leave_node_cidr():
    raw = config_from("public.toml", **{"cilium.bgp.router_address": "10.10.1.1", "cilium.bgp.node_asn": 64513})
    assert parse(raw).cilium.announce == "bgp"


def test_pod_cidr_fits_one_block_per_node():
    raw = config_from("private.toml", **{"kubernetes.pod_cidr": "10.42.0.0/23"})
    assert len(raw["nodes"]) == 2
    parse(raw)
    raw["nodes"] = raw["nodes"][:1]
    raw["kubernetes"]["pod_cidr"] = "10.42.0.0/24"
    parse(raw)


@pytest.mark.parametrize("module", ["nvidia-drm", "i2c_dev", "xt_TPROXY"])
def test_kernel_module_names_accepted(module: str):
    raw = config_from("private.toml", **{"nodes.0.kernel_modules": [module]})
    assert parse(raw).nodes[0].kernel_modules == [module]


KERNEL_DISK_NAMES = [
    "sda", "sdb2", "vda", "hdb", "xvda", "nvme0n1", "nvme0n1p1", "nvme0c0n1", "mmcblk0", "mmcblk0p2",
    "mmcblk0boot0", "md0", "md127p1", "loop0", "nbd0", "rbd0", "sr0", "zram0", "pmem0", "pmem0s", "dm-0",
]


@pytest.mark.parametrize("name", KERNEL_DISK_NAMES)
def test_bare_kernel_disk_name_rejected(name: str):
    with pytest.raises(ConfigError, match=rf"'{name}' looks like a kernel device name; use '/dev/{name}', or a /dev/disk/by-id/ path"):
        parse(config_from("private.toml", **{"nodes.0.disk": name}))


@pytest.mark.parametrize(
    ("disk", "whole"),
    [
        ("/dev/sda1", "/dev/sda"),
        ("/dev/nvme0n1p1", "/dev/nvme0n1"),
        ("/dev/disk/by-id/nvme-Samsung_SSD_980_S64DNX0R123456-part1", "/dev/disk/by-id/nvme-Samsung_SSD_980_S64DNX0R123456"),
        ("/dev/disk/by-path/pci-0000:00:1f.2-ata-1-part2", "/dev/disk/by-path/pci-0000:00:1f.2-ata-1"),
    ],
)
def test_partition_disk_rejected(disk: str, whole: str):
    with pytest.raises(ConfigError, match=rf"'{re.escape(disk)}' is a partition; Talos installs to a whole disk, e\.g\. '{re.escape(whole)}'"):
        parse(config_from("private.toml", **{"nodes.0.disk": disk}))


@pytest.mark.parametrize("disk", ["/dev/disk/by-partuuid/0b8f2b5e-01", "/dev/disk/by-partlabel/EFI"])
def test_partition_symlink_disk_rejected(disk: str):
    with pytest.raises(ConfigError, match=rf"'{re.escape(disk)}' is a partition; Talos installs to a whole disk"):
        parse(config_from("private.toml", **{"nodes.0.disk": disk}))


@pytest.mark.parametrize("disk", [" /dev/sda", "S64DNX0R123456 ", "ab\nc", "a\x85b", "a\u2028b", 'ab"c', "ab\\c", "ab: c", "ab #c"])
def test_disk_with_unsafe_characters_rejected(disk: str):
    with pytest.raises(ConfigError, match="must not contain control characters, double quotes, backslashes"):
        parse(config_from("private.toml", **{"nodes.0.disk": disk}))


@pytest.mark.parametrize(
    "disk",
    [
        "/dev/nvme0n1",
        "/dev/sda",
        "/dev/mmcblk0",
        "/dev/md0",
        "/dev/disk/by-id/nvme-Samsung_SSD_980_S64DNX0R123456",
        "/dev/disk/by-id/wwn-0x5002538e40a0b1c2",
        "/dev/disk/by-path/pci-0000:00:1f.2-ata-1",
        "S64DNX0R123456",
        "sdfake-serial-01",
        # Serials are kept verbatim.
        "serial:DATA",
        "RACK/01",
        "WD Blue 1TB",
        "O'Brien-01",
    ],
)
def test_disk_paths_and_serials_accepted(disk: str):
    assert parse(config_from("private.toml", **{"nodes.0.disk": disk})).nodes[0].disk == disk


@pytest.mark.parametrize("mac", ["AA:BB:CC:DD:EE:0F", "aa-bb-cc-dd-ee-0f", " Aa:bB:cc:dd:ee:0f "])
def test_mac_address_normalised(mac: str):
    assert parse(config_from("private.toml", **{"nodes.0.mac_address": mac})).nodes[0].mac_address == "aa:bb:cc:dd:ee:0f"


def test_dns_and_ntp_servers_may_be_lan_hosts():
    # The router, a node or a link-local resolver are all reachable at boot.
    raw = config_from("private.toml", **{"network.dns_servers": ["10.10.10.1", "10.10.10.101", "169.254.169.253"], "network.ntp_servers": ["10.10.10.1"]})
    parse(raw)


def test_bgp_router_may_be_the_default_gateway():
    raw = config_from("public.toml", **{"cilium.bgp.router_address": "10.10.10.1"})
    config = parse(raw)
    assert config.cilium.bgp.router_address == config.network.default_gateway


NO_ISSUER = {"certs.cluster_issuer": None}
NO_EXTERNAL = {"gateways.external": None, "addons.cloudflare.tunnel": False}
ISSUER, DNS, TUNNEL = "cloudflare-issuer", "cloudflare-dns", "cloudflare-tunnel"


@pytest.mark.parametrize(
    ("fixture", "overrides", "apps", "issuer"),
    [
        ("public.toml", {}, {ISSUER, DNS, TUNNEL}, "letsencrypt-production"),
        ("direct.toml", {}, {ISSUER, DNS}, "letsencrypt-production"),
        ("public.toml", NO_EXTERNAL, {ISSUER}, "letsencrypt-production"),
        ("cloudflare-custom-issuer.toml", {}, {ISSUER, DNS, TUNNEL}, "letsencrypt-dns01"),
        ("direct-custom-issuer.toml", NO_ISSUER, set(), "internal-ca"),
        ("direct-custom-issuer.toml", {}, set(), "acme-production"),
    ],
)
def test_cloudflare_addon_apps_and_issuer(fixture: str, overrides: dict, apps: set[str], issuer: str):
    cfg = parse(config_from(fixture, **overrides))
    rendered = {app for found in cfg.addon_apps.values() for app in found}
    assert rendered & {ISSUER, DNS, TUNNEL} == apps
    assert cfg.cluster_issuer == issuer


def test_skipped_addon_app_is_not_rendered():
    data = parse(config_from("direct.toml")).model_dump(mode="json", by_alias=True)
    rendered = plugin.Plugin(data, jinja2.Environment()).rendered
    network = addons.config_dir("cloudflare") / "kubernetes/apps/network"
    assert rendered(network)
    assert rendered(network / "cloudflare-dns/app/helmrelease.yaml.j2")
    assert not rendered(network / "cloudflare-tunnel")
    assert not rendered(network / "cloudflare-tunnel/app/helmrelease.yaml.j2")
    assert rendered(Path("template/config/kubernetes/apps/network/envoy-gateway/ks.yaml.j2"))


def test_template_cannot_print_an_unset_value():
    env = jinja2.Environment()
    plugin.Plugin(parse(config_from("private.toml")).model_dump(mode="json", by_alias=True), env)
    template = env.from_string("vlan: {{ vlan_tag }}")
    assert template.render(vlan_tag=100) == "vlan: 100"
    with pytest.raises(ValueError, match="prints a value that is not set"):
        template.render(vlan_tag=None)


def test_default_gateway_derived_from_node_cidr():
    raw = config_from("private.toml")
    assert "default_gateway" not in raw["network"]
    data = parse(raw).model_dump(mode="json")
    assert data["network"]["default_gateway"] == "10.10.10.1"


def test_coredns_address_default_and_override():
    kubernetes = parse(config_from("private.toml")).kubernetes
    assert str(kubernetes.coredns_address) == "10.43.0.10"
    assert kubernetes.coredns_address_overridden is False
    raw = config_from("private.toml", **{"kubernetes.service_cidr": "10.96.0.0/12"})
    assert parse(raw).kubernetes.coredns_address_overridden is False
    # Pinning the default explicitly must not count as an override.
    raw = config_from(
        "private.toml",
        **{"kubernetes.service_cidr": "10.96.0.0/12", "kubernetes.coredns_address": "10.96.0.10"},
    )
    assert parse(raw).kubernetes.coredns_address_overridden is False
    data = parse(config_from("public.toml")).model_dump(mode="json")["kubernetes"]
    assert data["coredns_address"] == "10.43.0.53"
    assert data["coredns_address_overridden"] is True
    raw = config_from("private.toml", **{"kubernetes.coredns_address": "192.168.9.9"})
    with pytest.raises(ConfigError, match="not inside service_cidr"):
        parse(raw)


def test_addons_disabled_unless_enabled():
    assert parse(config_from("private.toml")).addons.spegel.enabled is False
    empty_section = config_from("private.toml", **{"addons.spegel": {}})
    assert parse(empty_section).addons.spegel.enabled is False
    explicit = config_from("private.toml", **{"addons.spegel.enabled": True})
    assert parse(explicit).addons.spegel.enabled is True


def test_addon_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    apps = tmp_path / "my-dns/config/kubernetes/apps/network"
    (apps / "plain").mkdir(parents=True)
    (apps / "plain/ks.yaml").touch()
    (apps / "templated").mkdir()
    (apps / "templated/ks.yaml.j2").touch()
    # String annotations only resolve when the module is registered.
    (tmp_path / "my-dns/addon.py").write_text(
        "from __future__ import annotations\n"
        "from ipaddress import IPv4Address\n"
        "from addons import GatewayAddon\n"
        "class MyDns(GatewayAddon):\n"
        "    service = 'my-dns'\n"
        "    address: IPv4Address | None = None\n"
        "    requires = ('bare',)\n"
        "    conflicts = ('other',)\n"
    )
    monkeypatch.setattr(addons, "ADDONS_DIR", tmp_path)
    (tmp_path / "other").mkdir()
    with pytest.raises(ValueError, match="names 'bare', which is not an add-on"):
        addons.discover()
    (tmp_path / "bare").mkdir()
    found = addons.discover()
    assert list(found) == ["bare", "my-dns", "other"]
    assert found["bare"] is addons.Addon
    assert found["my-dns"](address="10.0.0.1").address == IPv4Address("10.0.0.1")
    assert addons.apps("my-dns") == [("network", "plain"), ("network", "templated")]
    addons.check_relations(found, {"bare", "other"})
    addons.check_relations(found, {"bare", "my-dns"})
    with pytest.raises(ValueError, match=r"addons\.my-dns requires the bare add-on"):
        addons.check_relations(found, {"my-dns"})
    with pytest.raises(ValueError, match=r"addons\.my-dns conflicts with the other add-on"):
        addons.check_relations(found, {"bare", "my-dns", "other"})
    (tmp_path / "bare/addon.py").touch()
    with pytest.raises(ValueError, match="define one Addon subclass"):
        addons.discover()
    (tmp_path / "bare/addon.py").unlink()
    (tmp_path / "my_dns").mkdir()
    with pytest.raises(ValueError, match="my_dns"):
        addons.discover()
    (tmp_path / "my_dns").rmdir()
    for app, error in [
        ("network/plain", r"add-on 'other': the app network/plain already belongs to add-on 'my-dns'"),
        ("network/envoy-gateway", r"the app network/envoy-gateway already belongs to template/config"),
        ("nowhere/app", r"add-on 'other': template/config has no namespace 'nowhere'"),
    ]:
        ks = tmp_path / "other/config/kubernetes/apps" / app / "ks.yaml"
        ks.parent.mkdir(parents=True)
        ks.touch()
        with pytest.raises(ValueError, match=error):
            addons.discover()
        ks.unlink()


def test_gateway_addon_joins_the_gateways():
    cfg = parse(config_from("private.toml"))
    assert cfg.gateway_services == ["envoy-external", "envoy-internal", "k8s-gateway"]
    assert "10.10.10.253" in cfg.gateway_addresses
    cfg = parse(config_from("private.toml", **{"addons.k8s-gateway.enabled": False}))
    assert cfg.gateway_services == ["envoy-external", "envoy-internal"]
    assert "10.10.10.253" not in cfg.gateway_addresses
    raw = config_from("private.toml", **{"addons.k8s-gateway": {"enabled": True}})
    with pytest.raises(ConfigError, match=r"addons\.k8s-gateway: gateway is required"):
        parse(raw)


def test_gateway_addon_subclass_still_needs_a_gateway():
    class Custom(addons.GatewayAddon):
        service = "custom"
        required = ("token",)

        token: str = ""

    Custom()
    with pytest.raises(ValueError, match="token is required"):
        Custom(enabled=True, gateway="10.10.10.250")
    with pytest.raises(ValueError, match="gateway is required"):
        Custom(enabled=True, token="t")


@pytest.mark.parametrize(
    ("lb_class", "node_ipam"),
    [
        ("io.cilium/node", True),
        ("metallb.io/metallb", False),
    ],
)
def test_gateway_addon_drives_the_node_flags(lb_class: str, node_ipam: bool):
    gateway = {"addons.k8s-gateway.gateway": {"load_balancer_class": lb_class}}
    cfg = parse(config_from("private.toml", **gateway))
    assert cfg.cilium_node_ipam_enabled is node_ipam
    assert cfg.lb_uses_nodes is True
    cfg = parse(config_from("private.toml", **gateway, **{"addons.k8s-gateway.enabled": False}))
    assert cfg.cilium_node_ipam_enabled is False
    assert cfg.lb_uses_nodes is False


UNIFI_DNS = {"enabled": True, "url": "https://10.10.10.1", "api_key": "key"}
PIHOLE_DNS = {"enabled": True, "url": "http://10.10.10.2", "password": "secret"}
CLOUDFLARE = {"enabled": True, "token": "token"}


@pytest.mark.parametrize(("name", "table"), [("unifi-dns", UNIFI_DNS), ("pihole-dns", PIHOLE_DNS)])
def test_dns_addons_conflict_with_k8s_gateway(name: str, table: dict):
    raw = config_from("private.toml", **{f"addons.{name}": table})
    with pytest.raises(ConfigError, match=rf"addons\.{name} conflicts with the k8s-gateway add-on"):
        parse(raw)


def test_dns_addons_run_together():
    disabled = {"addons.k8s-gateway.enabled": False}
    cfg = parse(config_from("private.toml", **disabled, **{"addons.unifi-dns": UNIFI_DNS, "addons.pihole-dns": PIHOLE_DNS}))
    assert set(cfg.enabled_addons) == {"cloudflare", "unifi-dns", "pihole-dns"}


@pytest.mark.parametrize("name", ADDONS)
def test_addon_only_renders_apps(name: str):
    config = addons.config_dir(name)
    assert addons.apps(name)
    for path in config.rglob("*"):
        if path.is_file():
            parts = path.relative_to(config).parts
            assert parts[:2] == ("kubernetes", "apps"), path
            assert parts[2:4] in addons.apps(name), path


def test_secret_policy_ignores_only_what_sops_regenerates():
    def encrypted(mac: str, enc: str, recipient: str = "age1a", regex: str = "^(data|stringData)$") -> bytes:
        meta = {
            "age": [{"recipient": recipient, "enc": enc}],
            "lastmodified": mac,
            "mac": mac,
            "encrypted_regex": regex,
            "version": "3.13.3",
        }
        return yaml.safe_dump_all([{"data": {"a": mac}, "sops": meta}] * 2).encode()

    assert render.policy(encrypted("1", "x")) == render.policy(encrypted("2", "y"))
    assert render.policy(encrypted("1", "x")) != render.policy(encrypted("1", "x", recipient="age1b"))
    assert render.policy(encrypted("1", "x")) != render.policy(encrypted("1", "x", regex="^data$"))


@pytest.mark.parametrize("target", ["../outside.yaml", "../missing.yaml"])
def test_render_rejects_a_linked_secret(
    target: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    (tmp_path / "kubernetes").mkdir()
    (tmp_path / "outside.yaml").write_text("plain")
    (tmp_path / "kubernetes/link.sops.yaml").symlink_to(target)
    (tmp_path / "makejinja.toml").write_text((REPO_ROOT / "makejinja.toml").read_text())
    (tmp_path / "cluster.toml").write_text((REPO_ROOT / ".github/template-tests/valid/internal.toml").read_text())
    monkeypatch.chdir(tmp_path)
    assert render.main() == 1
    assert "kubernetes/link.sops.yaml is a symbolic link" in capsys.readouterr().err
    assert (tmp_path / "outside.yaml").read_text() == "plain"
    assert not (tmp_path / "bootstrap").exists()


@pytest.mark.parametrize(
    ("name", "defaults", "required"),
    [
        ("unifi-dns", UNIFI_DNS, ("url", "api_key")),
        ("pihole-dns", PIHOLE_DNS, ("url", "password")),
    ],
)
def test_dns_addon_requires_its_settings(name: str, defaults: dict, required: tuple[str, ...]):
    def load(**settings) -> Config:
        table = {k: v for k, v in (defaults | settings).items() if v is not None}
        return parse(config_from("direct.toml", **{"addons.k8s-gateway": None, f"addons.{name}": table}))

    load()
    load(enabled=False, url=None, api_key=None, password=None)
    for field in required:
        with pytest.raises(ConfigError, match=rf"addons\.{name}: {field} is required"):
            load(**{field: None})
    for url in ("10.10.10.1", "http://10.10.10.2:", "http:///", "https://unifi.internal/", "https://a b"):
        with pytest.raises(ConfigError, match=rf"addons\.{name}\.url"):
            load(url=url)


# configure encrypts the rendered Secret, so test_render.py cannot read it.
@pytest.mark.parametrize(
    ("name", "table", "app", "key", "field"),
    [
        ("unifi-dns", UNIFI_DNS, "network/unifi-dns", "api-key", "api_key"),
        ("pihole-dns", PIHOLE_DNS, "network/pihole-dns", "password", "password"),
        ("cloudflare", CLOUDFLARE, "network/cloudflare-dns", "api-token", "token"),
        ("cloudflare", CLOUDFLARE, "cert-manager/cloudflare-issuer", "api-token", "token"),
    ],
)
def test_addon_secret_holds_any_credential(name: str, table: dict, app: str, key: str, field: str):
    credential = 'two words, "${x}" and \\'
    raw = config_from("direct.toml", **{"addons.k8s-gateway": None, f"addons.{name}": table | {field: credential}})
    env = jinja2.Environment(
        block_start_string="#%", block_end_string="%#", variable_start_string="#{", variable_end_string="}#",
        undefined=jinja2.StrictUndefined,
    )
    env.filters["b64encode"] = plugin.b64encode
    template = addons.config_dir(name) / f"kubernetes/apps/{app}/app/secret.sops.yaml.j2"
    data = parse(raw).model_dump(mode="json", by_alias=True)
    secret = yaml.safe_load(env.from_string(template.read_text()).render(addons=data["addons"]))
    assert secret["data"] == {key: base64.b64encode(credential.encode()).decode()}


def test_unknown_addon_rejected():
    raw = config_from("private.toml", **{"addons.nope.enabled": True})
    with pytest.raises(ConfigError, match=r"addons\.nope: Extra inputs are not permitted"):
        parse(raw)


def test_controller_count_ignores_workers():
    raw = config_from("private.toml")
    assert [n["controller"] for n in raw["nodes"]] == [True, False]
    assert parse(raw).controller_count == 1
    raw["nodes"][1]["controller"] = True
    assert parse(raw).controller_count == 2


def test_at_least_one_controller_required():
    raw = config_from("private.toml", **{"nodes.0.controller": False})
    with pytest.raises(ConfigError, match="at least one node must have controller = true"):
        parse(raw)
    raw["nodes"] = []
    with pytest.raises(ConfigError, match="nodes: List should have at least 1 item"):
        parse(raw)


# TOML integers, decimal strings and zero-padded strings all dump as plain
# ints: these render unquoted into YAML, where a leading zero means octal.
@pytest.mark.parametrize(
    ("vlan_tag", "router_asn", "node_asn"),
    [(100, 64513, 64514), ("100", "64513", "64514"), ("0100", "064513", "064514"), ("0" * 5000 + "100", 64513, 64514)],
)
def test_vlan_and_asn_normalised_to_int(vlan_tag, router_asn, node_asn):
    raw = config_from(
        "public.toml",
        **{"network.vlan_tag": vlan_tag, "cilium.bgp.router_asn": router_asn, "cilium.bgp.node_asn": node_asn},
    )
    data = parse(raw).model_dump(mode="json")
    assert data["network"]["vlan_tag"] == 100
    assert data["cilium"]["bgp"]["router_asn"] == 64513
    assert data["cilium"]["bgp"]["node_asn"] == 64514


def test_vlan_and_asn_integer_range_errors():
    raw = config_from("public.toml", **{"network.vlan_tag": 0})
    with pytest.raises(ConfigError, match="network.vlan_tag: 0 must be in the range 1-4094"):
        parse(raw)
    raw = config_from("public.toml", **{"cilium.bgp.node_asn": 4294967296})
    with pytest.raises(ConfigError, match="node_asn: 4294967296 must be in the range 1-4294967295"):
        parse(raw)


def test_ibgp_asns_accepted():
    raw = config_from("public.toml", **{"cilium.bgp.node_asn": "064513"})
    assert parse(raw).cilium.bgp.node_asn == 64513


def test_cloudflare_token_whitespace_stripped():
    raw = config_from("public.toml", **{"addons.cloudflare.token": "  fake\n"})
    assert parse(raw).addons.cloudflare.token == "fake"


def test_repository_whitespace_stripped():
    raw = config_from("private.toml", **{"repository.branch": " main\n"})
    assert parse(raw).repository.branch == "main"
    raw = config_from(
        "private.toml",
        **{"repository.url": "ssh://git@git.example.com/k8s/home-ops.git", "repository.known_hosts": " \n"},
    )
    with pytest.raises(ConfigError, match="known_hosts is required for ssh:// URLs to 'git.example.com'"):
        parse(raw)


def test_derived_fields_are_not_settable():
    raw = config_from("public.toml", controller_count=3)
    with pytest.raises(ConfigError, match="controller_count"):
        parse(raw)


def test_cert_sans_single_source():
    raw = config_from("public.toml")
    assert parse(raw).cert_sans == ["127.0.0.1", "10.10.10.254", "example.com"]
    raw = config_from("private.toml")
    assert parse(raw).cert_sans == ["127.0.0.1", "10.10.10.254"]


def test_uses_deploy_key_follows_url_scheme():
    assert parse(config_from("public.toml")).repository.uses_deploy_key is False
    assert parse(config_from("selfhosted.toml")).repository.uses_deploy_key is True
    with pytest.raises(ConfigError, match="uses_deploy_key"):
        parse(config_from("public.toml", **{"repository.uses_deploy_key": True}))


def test_webhook_provider_follows_the_external_gateway():
    assert parse(config_from("public.toml")).repository.webhook_provider == "github"
    assert parse(config_from("internal.toml")).repository.webhook_provider == "none"
    # Hosted Git providers reject the internal CA's certificate.
    assert parse(config_from("direct-custom-issuer.toml")).repository.webhook_provider == "github"
    untrusted = config_from("direct-custom-issuer.toml", **NO_ISSUER)
    assert parse(untrusted).repository.webhook_provider == "none"
    lan_git = config_from("internal.toml", **{"repository.webhook_provider": "generic-hmac"})
    assert parse(lan_git).repository.webhook_provider == "generic-hmac"
    assert parse(config_from("internal-webhook.toml")).repository.webhook_provider == "github"
    no_external = parse(config_from("public.toml", **NO_EXTERNAL))
    assert no_external.cluster_issuer == "letsencrypt-production"
    assert no_external.repository.webhook_provider == "none"


def test_single_controller_may_serve_api_on_own_address():
    assert parse(config_from("single-node.toml")).kubernetes.api.vip is True
    cfg = parse(config_from("single-node-no-vip.toml", **{"kubernetes.api.tls_sans": None}))
    assert cfg.kubernetes.api.vip is False
    assert cfg.cert_sans == ["127.0.0.1", "10.10.10.100"]


def test_tls_sans_accept_ip_addresses_without_duplicates():
    sans = ["k8s.example.com", "100.64.0.10", "127.0.0.1", "10.10.10.254", "k8s.example.com"]
    raw = config_from("private.toml", **{"kubernetes.api.tls_sans": sans})
    assert parse(raw).cert_sans == ["127.0.0.1", "10.10.10.254", "k8s.example.com", "100.64.0.10"]


def test_short_hostnames_and_idn_tlds_accepted():
    raw = config_from("private.toml", **{"domain.name": "example.xn--p1ai", "kubernetes.api.tls_sans": ["k8s", "k8s.example.xn--p1ai"]})
    cfg = parse(raw)
    assert cfg.domain.name == "example.xn--p1ai"
    assert cfg.kubernetes.api.tls_sans == ["k8s", "k8s.example.xn--p1ai"]


def test_empty_string_means_unset():
    raw = config_from("internal.toml", **{"gateways.external": "", "talos.schematic_id": ""})
    cfg = parse(raw)
    assert cfg.gateways.external is None
    assert cfg.talos.schematic_id is None
    raw = config_from("public.toml")
    raw["nodes"][1]["schematic_id"] = ""
    cfg = parse(raw)
    assert cfg.nodes[1].schematic_id == cfg.talos.schematic_id
    raw = config_from("private.toml", **{"gateways.external": ""})
    with pytest.raises(ConfigError, match="tunnel requires gateways.external"):
        parse(raw)


def test_empty_placeholders_fall_back_to_defaults():
    # The sample's `default_gateway = ""`, `vlan_tag = ""` and
    # `coredns_address = ""` must validate like omitted keys, derived defaults
    # included.
    raw = config_from(
        "private.toml",
        **{"network.default_gateway": "", "network.vlan_tag": "", "kubernetes.coredns_address": ""},
    )
    data = parse(raw).model_dump(mode="json")
    assert data["network"]["default_gateway"] == "10.10.10.1"
    assert data["network"]["vlan_tag"] is None
    assert data["kubernetes"]["coredns_address"] == "10.43.0.10"
    raw = config_from("private.toml", **{"kubernetes.service_cidr": "10.96.0.0/16", "kubernetes.coredns_address": ""})
    assert parse(raw).model_dump(mode="json")["kubernetes"]["coredns_address"] == "10.96.0.10"


def test_errors_omit_default_factory_noise():
    raw = config_from("public.toml", **{"network.vlan_tag": "5000"})
    with pytest.raises(ConfigError) as excinfo:
        parse(raw)
    assert str(excinfo.value) == "network.vlan_tag: '5000' must be in the range 1-4094"


def test_schematic_id_inherits_from_talos_section():
    raw = config_from("public.toml")
    cfg = parse(raw)
    assert cfg.nodes[0].schematic_id == cfg.talos.schematic_id
    assert cfg.nodes[1].schematic_id is not None


def test_node_defaults_exported():
    data = parse(config_from("private.toml")).model_dump(mode="json")
    node = data["nodes"][0]
    assert node["mtu"] == 1500
    assert node["secureboot"] is False
    assert node["kernel_modules"] == []


def test_gateways_may_leave_node_cidr_only_with_bgp():
    with_bgp = config_from("public.toml", **{"gateways.external": "192.168.50.1"})
    parse(with_bgp)  # public.toml enables BGP
    without_bgp = config_from("private.toml", **{"gateways.external": "192.168.50.1"})
    with pytest.raises(ConfigError, match="required when cilium.announce is 'l2'"):
        parse(without_bgp)
    unannounced = config_from("private.toml", **{"gateways.external": "192.168.50.1", "cilium.announce": "none"})
    parse(unannounced)


def test_announce_mode_defaults_and_consistency():
    assert parse(config_from("public.toml")).cilium.announce == "bgp"
    assert parse(config_from("private.toml")).cilium.announce == "l2"
    raw = config_from("private.toml", **{"cilium.announce": "bgp"})
    with pytest.raises(ConfigError, match="cilium.announce 'bgp' requires cilium.bgp"):
        parse(raw)
    raw = config_from("public.toml", **{"cilium.announce": "l2"})
    with pytest.raises(ConfigError, match="cilium.bgp is configured but cilium.announce is 'l2'"):
        parse(raw)


def test_gateway_accepts_load_balancer_class():
    raw = config_from("private.toml", **{
        "gateways.internal": {"load_balancer_class": "tailscale"},
        "gateways.external": {"load_balancer_class": "io.cilium/node"},
    })
    cfg = parse(raw)
    assert cfg.gateways.internal.address is None
    assert cfg.gateway_ips == {"addons.k8s-gateway.gateway": cfg.addons.k8s_gateway.gateway.address}
    assert cfg.cilium_node_ipam_enabled is True
    assert cfg.gateway_addresses == ["10.10.10.253"]
    data = cfg.model_dump(mode="json", by_alias=True)
    assert data["gateways"]["external"] == {"address": None, "load_balancer_class": "io.cilium/node", "node_ports": False}
    assert data["addons"]["k8s-gateway"]["gateway"] == {"address": "10.10.10.253", "load_balancer_class": None, "node_ports": False}
    assert parse(config_from("private.toml")).cilium_node_ipam_enabled is False


@pytest.mark.parametrize(
    ("lb_class", "node_ports"),
    [
        ("tailscale", False),
        ("example.com/cloud-lb", True),
    ],
)
def test_gateway_node_ports_only_for_classes_that_need_them(lb_class: str, node_ports: bool):
    raw = config_from("private.toml", **{"gateways.internal": {"load_balancer_class": lb_class}})
    assert parse(raw).gateways.internal.node_ports is node_ports


@pytest.mark.parametrize(
    ("gateways", "lb_uses_nodes"),
    [
        ({}, False),
        ({"gateways.internal": {"load_balancer_class": "tailscale"}}, False),
        ({"gateways.external": {"load_balancer_class": "io.cilium/node"}}, True),
        ({"gateways.internal": {"load_balancer_class": "metallb.io/metallb"}}, True),
    ],
)
def test_lb_uses_nodes(gateways: dict, lb_uses_nodes: bool):
    assert parse(config_from("private.toml", **gateways)).lb_uses_nodes is lb_uses_nodes


@pytest.mark.parametrize("gateway", [{}, {"address": "10.10.10.252", "load_balancer_class": "tailscale"}])
def test_gateway_needs_exactly_one_of_address_or_class(gateway):
    raw = config_from("private.toml", **{"gateways.internal": gateway})
    with pytest.raises(ConfigError, match="set exactly one of address or load_balancer_class"):
        parse(raw)


@pytest.mark.parametrize("lb_class", ["not a class", "a" * 64, "example..com/x", "example.com/", "/x"])
def test_gateway_class_must_be_qualified_name(lb_class: str):
    raw = config_from("private.toml", **{"gateways.internal": {"load_balancer_class": lb_class}})
    with pytest.raises(ConfigError, match=r"gateways\.internal\.load_balancer_class: String should match pattern"):
        parse(raw)


def test_gateway_class_prefix_length():
    ok = ".".join(["a" * 63] * 4)[:253]
    parse(config_from("private.toml", **{"gateways.internal": {"load_balancer_class": f"{ok}/x"}}))
    raw = config_from("private.toml", **{"gateways.internal": {"load_balancer_class": f"{ok}a/x"}})
    with pytest.raises(ConfigError, match="the prefix must be at most 253 characters"):
        parse(raw)


@pytest.mark.parametrize("lb_class", ["io.cilium/l2-announcer", "io.cilium/bgp-control-plane"])
def test_gateway_class_rejects_cilium_lb_ipam(lb_class: str):
    raw = config_from("private.toml", **{"gateways.internal": {"load_balancer_class": lb_class}})
    with pytest.raises(ConfigError, match="is Cilium's own LB IPAM: set an address instead"):
        parse(raw)


def test_one_envoy_gateway_on_node_ipam():
    node = {"load_balancer_class": "io.cilium/node"}
    raw = config_from("private.toml", **{"gateways.internal": node, "gateways.external": node})
    with pytest.raises(ConfigError, match=r"gateways\.internal and gateways\.external both use load_balancer_class 'io\.cilium/node'"):
        parse(raw)
    # k8s-gateway listens on :53 only.
    parse(config_from("private.toml", **{"gateways.internal": node, "addons.k8s-gateway.gateway": node}))


@pytest.mark.parametrize("addr", ["0.0.0.0", "127.0.0.1", "169.254.1.1", "224.0.0.1", "255.255.255.255"])
def test_unannounced_gateway_must_be_routable(addr: str):
    raw = config_from("private.toml", **{"gateways.external": addr, "cilium.announce": "none"})
    with pytest.raises(ConfigError, match=rf"gateways\.external {re.escape(addr)} is not routable"):
        parse(raw)


def test_cilium_networks_needed():
    assert parse(config_from("private.toml")).cilium_networks_needed is True
    raw = config_from("private.toml", **{"cilium.announce": "none"})
    assert parse(raw).cilium_networks_needed is True  # the pool
    assert parse(config_from("lb-class.toml")).cilium_networks_needed is False


def test_schema_file_matches_model():
    committed = json.loads((REPO_ROOT / "cluster.schema.json").read_text())
    assert committed == schema(), "cluster.schema.json is stale: run `mise run //template:schema`"


def test_schema_omits_computed_fields():
    assert "cluster_issuer" not in schema()["properties"]
