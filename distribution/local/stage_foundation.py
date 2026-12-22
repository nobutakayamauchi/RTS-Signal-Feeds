"""Install a reviewed offline dependency into a NEW, private Python import root.

Usage: python3 -ISB distribution/local/stage_foundation.py /trusted/ai-foundation /new/path
No repository imports, network, shell commands, in-place changes or key generation.
"""
import argparse
import hashlib
from pathlib import Path

# Reviewed ai-foundation main 4c349eb8e264e1869946b8cf8777a2db6d8109c6.
PINS = {
    "criteria": "898e05f1191a0dc4ed1de19d4b9a32fe89b1fcaf9c48e86c589e2159815b324e",
    "route_check": "c0d841d1854702a6b3545ca76346a8984276cb7215eff54c5781b3d11a68ae06",
    "skill_gate": "1aad735f3ed6de666bb6aa22b166fc32c659dfc555c841961e91d2b268ccbd3d",
    "skill_inventory": "fb1a32015cc439eca1eb0eea4dc7398b69b2dfef6bfb4fba57d977b98a9c9119",
    "one_shot": "df4399f1fa674b4eb53549ecd213c7d328ba697ea6cf3bf55a19456d2c65770c",
}


def stage(source, destination):
    modules = {}
    for name, pin in PINS.items():
        path = source / "scripts" / (name + ".py")
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("expected a regular local source")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != pin:
            raise ValueError(f"review the changed dependency: {name}")
        modules[path.name] = content
    destination.mkdir(mode=0o700)
    package = destination / "rts_foundation"
    package.mkdir(mode=0o700)
    for name, content in modules.items():
        (package / name).write_bytes(content)
    (package / "__init__.py").touch(exist_ok=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    options = parser.parse_args()
    stage(options.source, options.destination)
