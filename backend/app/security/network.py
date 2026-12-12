"""Trusted reverse-proxy client IP extraction and normalization."""

from __future__ import annotations

import ipaddress
from typing import Sequence

from starlette.requests import Request

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def parse_trusted_proxy_cidrs(cidrs: Sequence[str]) -> tuple[IPNetwork, ...]:
    """Parse and validate configured trusted proxy IP/CIDR entries."""
    networks: list[IPNetwork] = []
    for raw in cidrs:
        cleaned = raw.strip()
        if not cleaned:
            continue
        networks.append(ipaddress.ip_network(cleaned, strict=False))
    return tuple(networks)


def _is_trusted_ip(ip_obj: IPAddress, trusted_networks: Sequence[IPNetwork]) -> bool:
    return any(ip_obj in net for net in trusted_networks)


def extract_client_ip(
    request: Request,
    trusted_networks: Sequence[IPNetwork] = (),
) -> str | None:
    """Safely extract and normalize client IP address.

    - Ignores X-Forwarded-For unless the immediate peer IP is inside trusted_networks.
    - Walks X-Forwarded-For from right to left, skipping trusted proxy hops.
    - Rejects malformed forwarded hops and falls back to normalized peer IP.
    """
    if request.client is None or not request.client.host:
        return None

    peer_raw = request.client.host.strip()
    if not peer_raw:
        return None

    try:
        peer_ip = ipaddress.ip_address(peer_raw)
    except ValueError:
        # Preserve ASGI TestClient sentinel ("testclient") without trusting forwarded headers.
        return peer_raw if peer_raw == "testclient" else None

    if not trusted_networks or not _is_trusted_ip(peer_ip, trusted_networks):
        return str(peer_ip)

    xff_raw = request.headers.get("X-Forwarded-For")
    if not xff_raw:
        return str(peer_ip)

    parts = [part.strip() for part in xff_raw.split(",")]
    if not parts or any(not p for p in parts):
        return str(peer_ip)

    parsed_hops: list[IPAddress] = []
    for hop in parts:
        try:
            parsed_hops.append(ipaddress.ip_address(hop))
        except ValueError:
            # Reject entire spoofed/malformed header chain
            return str(peer_ip)

    # Walk right-to-left (closest to server first) to find first untrusted client IP
    for hop_ip in reversed(parsed_hops):
        if not _is_trusted_ip(hop_ip, trusted_networks):
            return str(hop_ip)

    # All hops were trusted proxies; return leftmost validated hop
    return str(parsed_hops[0])
