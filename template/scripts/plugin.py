import base64
import json
import re
from pathlib import Path

import addons
import makejinja


def read_file(file_path: str) -> str:
    try:
        content = Path(file_path).read_text().strip()
    except FileNotFoundError:
        raise FileNotFoundError(f"File not found: {file_path}") from None
    if not content:
        raise ValueError(f"{file_path} is empty")
    return content


def _age_key(kind: str, pattern: str) -> str:
    match = re.search(pattern, read_file("age.key"))
    if not match:
        raise ValueError(f"Could not find the {kind} key in age.key")
    return match.group(1)


# Both patterns also match the post-quantum form: age1pq1... and
# AGE-SECRET-KEY-PQ-1...
def age_public_key() -> str:
    return _age_key("public", r"# public key: (age1\w+)")


def age_private_key() -> str:
    return _age_key("private", r"(AGE-SECRET-KEY-(?:PQ-)?1\w+)")


def b64encode(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def _cloudflare_tunnel() -> dict[str, str]:
    file_path = "cloudflare-tunnel.json"
    try:
        tunnel = json.loads(read_file(file_path))
    except json.JSONDecodeError:
        raise ValueError(f"Could not decode JSON file: {file_path}") from None
    for field in ("AccountTag", "TunnelID", "TunnelSecret"):
        if not tunnel.get(field):
            raise ValueError(f"'{field}' is missing or empty in {file_path}")
    return tunnel


def cloudflare_tunnel_id() -> str:
    return _cloudflare_tunnel()["TunnelID"]


# The TUNNEL_TOKEN format of cloudflared.
def cloudflare_tunnel_secret() -> str:
    tunnel = _cloudflare_tunnel()
    token = {"a": tunnel["AccountTag"], "t": tunnel["TunnelID"], "s": tunnel["TunnelSecret"]}
    return b64encode(json.dumps(token, separators=(",", ":")))


class Plugin(makejinja.plugin.Plugin):
    def __init__(self, data: makejinja.plugin.Data) -> None:
        self.addons = [name for name, addon in data["addons"].items() if addon["enabled"]]

    def addon_apps(self, namespace: str) -> list[str]:
        return sorted(
            app
            for name in self.addons
            for app_namespace, app in addons.apps(name)
            if app_namespace == namespace
        )

    def filters(self) -> makejinja.plugin.Filters:
        return [b64encode]

    def functions(self) -> makejinja.plugin.Functions:
        return [
            age_public_key,
            age_private_key,
            cloudflare_tunnel_id,
            cloudflare_tunnel_secret,
            read_file,
            self.addon_apps,
        ]
