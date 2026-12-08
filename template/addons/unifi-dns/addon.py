from typing import Self

from addons import Addon, ServerUrl
from pydantic import model_validator


class UnifiDns(Addon):
    conflicts = ("k8s-gateway",)

    url: ServerUrl = ""
    api_key: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.enabled:
            for field in ("url", "api_key"):
                if not getattr(self, field):
                    raise ValueError(f"{field} is required when the add-on is enabled")
        return self
