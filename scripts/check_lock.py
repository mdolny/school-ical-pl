"""Check that the hashed lockfiles still match requirements.txt and the dev group.

Run by CI (lint job) and usable locally: `python3 scripts/check_lock.py`. It fails when a pin in
requirements.txt or [dependency-groups] dev is missing from its lockfile or has another version,
when a lock entry has no hash, or when the two lockfiles disagree on a shared package.
Fix a failure with `scripts/lock.sh` (needs uv).
"""

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins(lines: list[str]) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in lines:
        match = PIN.match(line.strip())
        if match:
            pins[_norm(match[1])] = match[2]
    return pins


def _lock(path: Path, errors: list[str]) -> dict[str, str]:
    entries = re.split(r"\n(?=[A-Za-z0-9])", path.read_text(encoding="utf-8"))
    locked: dict[str, str] = {}
    for entry in entries:
        match = PIN.match(entry)
        if not match:
            continue
        locked[_norm(match[1])] = match[2]
        if "--hash=sha256:" not in entry:
            errors.append(f"{path.name}: {match[1]} has no hash")
    return locked


def main() -> int:
    errors: list[str] = []
    runtime = _pins(
        (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    )
    groups = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = _pins(groups.get("dependency-groups", {}).get("dev", []))
    lock = _lock(ROOT / "requirements.lock", errors)
    dev_lock = _lock(ROOT / "requirements-dev.lock", errors)

    for wanted, locked, name in (
        (runtime, lock, "requirements.lock"),
        (runtime | dev, dev_lock, "requirements-dev.lock"),
    ):
        for package, version in sorted(wanted.items()):
            if locked.get(package) != version:
                errors.append(
                    f"{name}: {package}=={version} expected, found {locked.get(package)}"
                )
    for package, version in sorted(lock.items()):
        if dev_lock.get(package) != version:
            errors.append(
                f"requirements-dev.lock: {package} differs from requirements.lock"
            )

    for error in errors:
        print(f"FAIL {error}")
    if errors:
        print("Regenerate with: scripts/lock.sh")
        return 1
    print(f"OK lockfiles match ({len(lock)} runtime, {len(dev_lock)} dev packages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
