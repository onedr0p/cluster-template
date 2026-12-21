"""Add-ons: optional Flux Kustomizations, one directory each in template/addons.

    <name>/config/    kubernetes/apps/<namespace>/<app>/ trees, each with a
                      ks.yaml, rendered on top of template/config while the
                      add-on is enabled; the namespace must be one that
                      template/config already has, and the app a new one
    <name>/addon.py   optional: one Addon subclass that adds fields to the
                      [addons.<name>] table of cluster.toml, or overrides
                      what Addon declares
"""

import importlib.util
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Self

from gateway import OptionalGatewaySpec
from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    from validate import Config

ADDONS_DIR = Path(__file__).resolve().parents[1] / "addons"
CORE_APPS = Path(__file__).resolve().parents[1] / "config/kubernetes/apps"

# Empty matches, so that a disabled add-on needs no value.
ServerUrl = Annotated[
    str, Field(pattern=r"^(https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?)?$")
]


class Addon(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Every field needs a default: the table may be left out of cluster.toml.
    enabled: bool = False

    requires: ClassVar[tuple[str, ...]] = ()

    # check_relations is symmetric: one side of a pair declares it.
    conflicts: ClassVar[tuple[str, ...]] = ()

    # Fields that need a value while the add-on is enabled.
    required: ClassVar[tuple[str, ...]] = ()

    # Template functions that exist while the add-on is enabled.
    functions: ClassVar[tuple[Callable[..., Any], ...]] = ()

    # The apps of the add-on that this cluster.toml does not render.
    def skipped_apps(self, config: Config) -> set[str]:
        return set()

    # Raises ValueError for a cluster.toml that the add-on cannot work with.
    def check_config(self, config: Config) -> None:
        pass

    @model_validator(mode="after")
    def required_when_enabled(self) -> Self:
        if self.enabled:
            for field in self.required:
                if not getattr(self, field):
                    raise ValueError(f"{field} is required when the add-on is enabled")
        return self


# `service` must be the name of the add-on's LoadBalancer Service in the
# network namespace: the Cilium LB IPAM pool selects Services by name.
class GatewayAddon(Addon):
    service: ClassVar[str]

    gateway: OptionalGatewaySpec = None

    # Not in `required`, which a subclass replaces with its own fields.
    @model_validator(mode="after")
    def gateway_required(self) -> Self:
        if self.enabled and self.gateway is None:
            raise ValueError("gateway is required when the add-on is enabled")
        return self


# `issuer` must be the name of a ClusterIssuer that an app of the add-on
# creates. It issues the wildcard certificate unless certs.cluster_issuer
# names another one.
class IssuerAddon(Addon):
    issuer: ClassVar[str]


def config_dir(name: str) -> Path:
    return ADDONS_DIR / name / "config"


def apps(name: str) -> list[tuple[str, str]]:
    entries = config_dir(name).glob("kubernetes/apps/*/*/ks.yaml*")
    return sorted({path.parts[-3:-1] for path in entries if path.name in ("ks.yaml", "ks.yaml.j2")})


def _load(path: Path) -> type[Addon]:
    spec = importlib.util.spec_from_file_location(f"addon_{path.parent.name}", path)
    module = importlib.util.module_from_spec(spec)
    # pydantic resolves string annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    models = [
        value
        for value in vars(module).values()
        if isinstance(value, type) and issubclass(value, Addon) and value.__module__ == module.__name__
    ]
    if len(models) != 1:
        raise ValueError(f"{path}: define one Addon subclass, or delete the file for the default table")
    return models[0]


def discover() -> dict[str, type[Addon]]:
    found = {}
    owners = {path.parts[-3:-1]: "template/config" for path in CORE_APPS.glob("*/*/ks.yaml*")}
    for directory in sorted(ADDONS_DIR.glob("*/")):
        name = directory.name
        # The name becomes a field with '-' as '_', so a '_' could collide.
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise ValueError(f"add-on directory {name!r}: use lowercase letters, digits and '-'")
        module = directory / "addon.py"
        found[name] = _load(module) if module.exists() else Addon
        for namespace, app in apps(name):
            # Only the namespaces of template/config list their apps for Flux.
            if not any((CORE_APPS / namespace).glob("kustomization.yaml*")):
                raise ValueError(f"add-on {name!r}: template/config has no namespace {namespace!r}")
            if (namespace, app) in owners:
                raise ValueError(
                    f"add-on {name!r}: the app {namespace}/{app} "
                    f"already belongs to {owners[namespace, app]}"
                )
            owners[namespace, app] = f"add-on {name!r}"
    for name, addon in found.items():
        for other in (*addon.requires, *addon.conflicts):
            if other not in found:
                raise ValueError(f"add-on {name!r} names {other!r}, which is not an add-on")
    return found


def check_relations(found: dict[str, type[Addon]], enabled: set[str]) -> None:
    for name in sorted(enabled):
        for required in found[name].requires:
            if required not in enabled:
                raise ValueError(
                    f"addons.{name} requires the {required} add-on: "
                    f"set enabled = true in [addons.{required}]"
                )
        for other in found[name].conflicts:
            if other in enabled:
                raise ValueError(
                    f"addons.{name} conflicts with the {other} add-on: enable only one of them"
                )
