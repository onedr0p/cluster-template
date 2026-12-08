"""The gateway type of cluster.toml: a LoadBalancer Service's address or class.

Shared by the validator and by add-ons that deploy a LoadBalancer Service.
"""

from ipaddress import IPv4Address
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
    model_validator,
)

# A Kubernetes qualified name, as used by Service.spec.loadBalancerClass:
# an optional DNS subdomain prefix (at most 253 characters, checked in
# _lb_class) and a name of at most 63 characters.
DNS_LABEL = r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?"
LB_CLASS_PATTERN = rf"^({DNS_LABEL}(\.{DNS_LABEL})*/)?[A-Za-z0-9]([-A-Za-z0-9_.]{{0,61}}[A-Za-z0-9])?$"
# Cilium's own LB IPAM classes; gateways get LB IPAM through an address.
CILIUM_LB_IPAM_CLASSES = ["io.cilium/l2-announcer", "io.cilium/bgp-control-plane"]


def _lb_class(value: str) -> str:
    prefix, _, _ = value.rpartition("/")
    if len(prefix) > 253:
        raise ValueError(f"{value!r}: the prefix must be at most 253 characters")
    if value in CILIUM_LB_IPAM_CLASSES:
        raise ValueError(
            f"{value!r} is Cilium's own LB IPAM: set an address instead "
            "(cilium.announce selects L2 or BGP)"
        )
    return value


class Gateway(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"oneOf": [{"required": ["address"]}, {"required": ["load_balancer_class"]}]},
    )

    # Either a LoadBalancer IP that Cilium LB IPAM assigns (and announces
    # per cilium.announce), or the loadBalancerClass of another
    # implementation, e.g. "io.cilium/node" to serve on the nodes' own IPs
    # or "tailscale" for the Tailscale Kubernetes operator.
    address: IPv4Address | None = None
    load_balancer_class: Annotated[str, Field(pattern=LB_CLASS_PATTERN), AfterValidator(_lb_class)] | None = None

    # Whether the gateway's Service keeps its NodePorts. Cilium (an address
    # or io.cilium/*) and the Tailscale operator, which proxies to the
    # ClusterIP, do not use them; other load balancers often forward to them.
    @computed_field
    @property
    def node_ports(self) -> bool:
        lb_class = self.load_balancer_class
        return lb_class not in (None, "tailscale") and not lb_class.startswith("io.cilium/")

    @model_validator(mode="after")
    def check(self) -> Self:
        if (self.address is None) == (self.load_balancer_class is None):
            raise ValueError("set exactly one of address or load_balancer_class")
        return self


def _gateway(value: Any) -> Any:
    """A bare string is shorthand for {address = "<ip>"}."""
    return {"address": value} if isinstance(value, str) else value


def _optional_gateway(value: Any) -> Any:
    return _gateway(None if value == "" else value)


type GatewaySpec = Annotated[
    Gateway,
    BeforeValidator(_gateway, json_schema_input_type=IPv4Address | Gateway),
]
type OptionalGatewaySpec = Annotated[
    Gateway | None,
    BeforeValidator(_optional_gateway, json_schema_input_type=IPv4Address | Gateway | Literal[""] | None),
]
