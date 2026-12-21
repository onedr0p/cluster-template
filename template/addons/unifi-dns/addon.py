from addons import Addon, ServerUrl


class UnifiDns(Addon):
    conflicts = ("k8s-gateway",)
    required = ("url", "api_key")

    url: ServerUrl = ""
    api_key: str = ""
