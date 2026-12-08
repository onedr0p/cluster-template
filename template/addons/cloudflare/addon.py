import base64
import json
from pathlib import Path
from typing import Annotated, Self

from addons import IssuerAddon
from pydantic import StringConstraints, model_validator

TUNNEL_FILE = Path("cloudflare-tunnel.json")


def _tunnel() -> dict[str, str]:
    try:
        tunnel = json.loads(TUNNEL_FILE.read_text())
    except FileNotFoundError:
        raise FileNotFoundError(f"{TUNNEL_FILE} not found: see the README") from None
    except json.JSONDecodeError:
        raise ValueError(f"Could not decode JSON file: {TUNNEL_FILE}") from None
    for field in ("AccountTag", "TunnelID", "TunnelSecret"):
        if not tunnel.get(field):
            raise ValueError(f"'{field}' is missing or empty in {TUNNEL_FILE}")
    return tunnel


def cloudflare_tunnel_id() -> str:
    return _tunnel()["TunnelID"]


# The TUNNEL_TOKEN format of cloudflared.
def cloudflare_tunnel_token() -> str:
    tunnel = _tunnel()
    token = {"a": tunnel["AccountTag"], "t": tunnel["TunnelID"], "s": tunnel["TunnelSecret"]}
    return base64.b64encode(json.dumps(token, separators=(",", ":")).encode()).decode()


class Cloudflare(IssuerAddon):
    issuer = "letsencrypt-production"
    functions = (cloudflare_tunnel_id, cloudflare_tunnel_token)

    token: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    tunnel: bool = False

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.enabled and not self.token:
            raise ValueError("token is required when the add-on is enabled")
        return self

    def skipped_apps(self, config) -> set[str]:
        skipped = set()
        # cloudflare-dns only publishes the routes of envoy-external.
        if config.gateways.external is None:
            skipped.add("cloudflare-dns")
        if not self.tunnel:
            skipped.add("cloudflare-tunnel")
        return skipped

    def check_config(self, config) -> None:
        if self.tunnel and config.gateways.external is None:
            raise ValueError("tunnel requires gateways.external")
