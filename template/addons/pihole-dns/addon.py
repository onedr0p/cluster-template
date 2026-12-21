from addons import Addon, ServerUrl


class PiholeDns(Addon):
    conflicts = ("k8s-gateway",)
    required = ("url", "password")

    url: ServerUrl = ""
    # Pi-hole allows no password, but sops leaves an empty value in plain
    # text and check-sops rejects a Secret without an encrypted value.
    password: str = ""
