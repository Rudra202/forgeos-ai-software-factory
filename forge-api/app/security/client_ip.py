"""Client IP resolution with an explicit trusted-proxy policy.

The client IP feeds login and registration throttling and the audit log, so it must not be forgeable.

Policy:

* ``X-Forwarded-For`` is ignored unless the direct TCP peer is a configured trusted proxy
  (``FORGE_TRUSTED_PROXIES``; empty by default). Without trusted proxies the client IP is the peer.
* When the peer is trusted, the header is read **right to left**, skipping addresses that are themselves
  trusted proxies; the first untrusted address is the client ("rightmost untrusted"). Entries to its left
  were supplied by whoever connected to the first trusted proxy and are never believed.
* A malformed entry where the client should be stops the walk and the peer address is used instead.

Why the local Next.js proxy is *not* trusted by default: for ``/api/*`` rewrites Next.js keeps an
incoming ``X-Forwarded-For`` header unchanged and only fills it in when absent, so the browser fully
controls the header. Trust it only when an edge proxy in front of Next.js overwrites or appends the real
client address (e.g. nginx ``proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for``).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from functools import lru_cache

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
MAX_FORWARDED_ENTRIES = 20


@lru_cache(maxsize=32)
def _networks(proxies: tuple[str, ...]) -> tuple[IPNetwork, ...]:
    return tuple(ipaddress.ip_network(p, strict=False) for p in proxies)


def _parse(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    value = value.strip()
    if value.startswith("[") and "]" in value:  # "[2001:db8::1]:443"
        value = value[1:value.index("]")]
    elif value.count(":") == 1:  # "203.0.113.7:51234"
        value = value.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    # Report IPv4-mapped IPv6 peers ("::ffff:1.2.3.4") as IPv4 so they match IPv4 proxy rules and limits.
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


def _trusted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, networks: Iterable[IPNetwork]) -> bool:
    return any(ip.version == net.version and ip in net for net in networks)


def resolve_client_ip(peer: str | None, forwarded_for: str | None, trusted_proxies: Iterable[str]) -> str | None:
    """Return the client IP for a request (or None when nothing usable is known)."""
    networks = _networks(tuple(trusted_proxies))
    peer_ip = _parse(peer) if peer else None
    if peer_ip is None:
        # Non-IP peers (e.g. unix sockets, test clients) are reported as-is and never trusted.
        return peer[:45] if peer else None
    if not networks or not forwarded_for or not _trusted(peer_ip, networks):
        return str(peer_ip)

    entries = [e for e in forwarded_for.split(",") if e.strip()][-MAX_FORWARDED_ENTRIES:]
    candidate = peer_ip
    for raw in reversed(entries):
        ip = _parse(raw)
        if ip is None:
            return str(peer_ip)  # garbage where the client should be: don't guess
        candidate = ip
        if not _trusted(ip, networks):
            return str(ip)
    return str(candidate)  # every hop was a trusted proxy: the leftmost one is the best we know
