from typing import Self

from addons import Addon, ServerUrl
from pydantic import model_validator


class PiholeDns(Addon):
    conflicts = ("k8s-gateway",)

    url: ServerUrl = ""
    # Pi-hole allows no password, but sops leaves an empty value in plain
    # text and check-sops rejects a Secret without an encrypted value.
    password: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.enabled:
            for field in ("url", "password"):
                if not getattr(self, field):
                    raise ValueError(f"{field} is required when the add-on is enabled")
        return self
