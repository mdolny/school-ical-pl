"""Where the server may listen: without auth, on this machine only (security M2)."""

import ipaddress
from collections.abc import Sequence

# A socket's own name: (host, port, ...) for TCP, a path for a unix socket.
Address = str | bytes | tuple[object, ...]


def _is_local(address: Address) -> bool:
    if isinstance(address, (str, bytes)):
        return True  # a unix socket
    try:
        return ipaddress.ip_address(str(address[0])).is_loopback
    except ValueError:
        return False


def check_bind(require_auth: bool, addresses: Sequence[Address]) -> None:
    """Raise when auth is off and any listening socket can be reached from another machine.

    No known socket counts as that too: what cannot be checked is not allowed.
    """
    if require_auth:
        return
    if not addresses or not all(_is_local(a) for a in addresses):
        raise RuntimeError(
            "REQUIRE_AUTH=false: refusing to listen beyond loopback. "
            "Bind 127.0.0.1, or set REQUIRE_AUTH=true with an ACCESS_TOKEN."
        )


def dev_server_host(require_auth: bool) -> str:
    """The address `python app.py` listens on."""
    return "0.0.0.0" if require_auth else "127.0.0.1"  # nosec B104
