"""Render the template: the inputs in makejinja.toml, then the config/
directory of every enabled add-on. Then encrypt the rendered secrets.

Usage (mise run //template:render): uv run --locked --no-dev template/scripts/render.py
"""

import json
import subprocess
import sys
from pathlib import Path

import addons
import typed_settings as ts
import validate
import yaml
from makejinja import makejinja
from makejinja.config import Config

SECRET_DIRS = ("bootstrap", "kubernetes", "talos")


def secret_paths() -> list[Path]:
    return sorted(path for root in SECRET_DIRS for path in Path(root).rglob("*.sops.*"))


def secret_files() -> list[Path]:
    return [path for path in secret_paths() if path.is_file()]


def sops(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["sops", *args], capture_output=True, check=False)


def decrypt(path: Path) -> bytes | None:
    result = sops("decrypt", str(path))
    return result.stdout if result.returncode == 0 else None


# The sops metadata of each document, without what a second encryption of
# the same content changes: what is left is the recipients and the rules.
def policy(encrypted: bytes) -> list:
    def scrub(node):
        if isinstance(node, dict):
            return {k: scrub(v) for k, v in node.items() if k not in ("enc", "lastmodified", "mac")}
        return [scrub(item) for item in node] if isinstance(node, list) else node

    return [scrub(document["sops"]) for document in yaml.safe_load_all(encrypted)]


def is_encrypted(path: Path) -> bool:
    result = sops("filestatus", str(path))
    return result.returncode == 0 and json.loads(result.stdout)["encrypted"]


def encrypt(before: dict[Path, tuple[bytes, bytes]]) -> int:
    for path in secret_files():
        if is_encrypted(path):
            continue
        result = sops("encrypt", "--in-place", str(path))
        if result.returncode != 0:
            print(f"{path}: {result.stderr.decode(errors='replace')}", file=sys.stderr)
            return 1
        if path not in before:
            continue
        encrypted, content = before[path]
        # The old file may hold other recipients or rules than .sops.yaml now.
        if content == decrypt(path) and policy(encrypted) == policy(path.read_bytes()):
            path.write_bytes(encrypted)
    return 0


def main() -> int:
    try:
        data = validate.load()
    except validate.ConfigError as e:
        print(f"config validation failed:\n{e}", file=sys.stderr)
        return 1
    config = ts.load_settings(
        Config, ts.default_loaders(appname="makejinja", config_files=(Path("makejinja.toml"),))
    )
    enabled = (addons.config_dir(name) for name, addon in data["addons"].items() if addon["enabled"])
    # makejinja and sops both write through a link to its target, which
    # check-secrets does not look at.
    links = [path for path in secret_paths() if path.is_symlink()]
    if links:
        for path in links:
            print(f"{path} is a symbolic link: replace it with a regular file", file=sys.stderr)
        return 1
    # sops encrypts with a new data key every time, so a secret that is
    # rendered again differs even when its values do not.
    before = {
        path: (path.read_bytes(), content)
        for path in secret_files()
        if path.suffix in (".yaml", ".yml") and (content := decrypt(path)) is not None
    }
    # makejinja renders an output path from the first input that has it, so
    # an add-on adds files to the core tree but cannot replace one.
    try:
        makejinja(ts.evolve(config, inputs=(*config.inputs, *enabled), data_vars={**config.data_vars, **data}))
    except OSError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        # A failed render leaves the secrets that it wrote in plain text.
        status = encrypt(before)
    return status


if __name__ == "__main__":
    sys.exit(main())
