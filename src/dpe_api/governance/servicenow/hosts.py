"""Which hosts the control plane may call for a tenant's ServiceNow integration, and which addresses are refused.

The instance URL is tenant-controlled, so it must not aim the shared control plane at its own network.
"""

from __future__ import annotations
import ipaddress
import os
from urllib.parse import urlsplit

SERVICENOW_SUFFIX = ".service-now.com"
ALLOWLIST_ENV = "DPE_SERVICENOW_ALLOWED_HOSTS"  # comma separated: exact host names or ``*.suffix`` patterns


def platform_allowlist() -> tuple[str, ...]:
    """Platform-configured extra hosts. Empty by default."""
    raw = os.environ.get(ALLOWLIST_ENV, "")
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _literal_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def host_allowed(host: str, allowlist: tuple[str, ...] | None = None) -> bool:
    """True for ``*.service-now.com`` and for hosts the platform allowlisted. IP literals never pass here."""
    name = host.strip().lower().rstrip(".")
    if not name or _literal_ip(name) is not None:
        return False
    if name.endswith(SERVICENOW_SUFFIX) and len(name) > len(SERVICENOW_SUFFIX):
        return True
    for entry in platform_allowlist() if allowlist is None else allowlist:
        if entry.startswith("*.") and name.endswith(entry[1:]) and len(name) > len(entry) - 1:
            return True
        if name == entry:
            return True
    return False


def url_host_allowed(url: str, allowlist: tuple[str, ...] | None = None) -> bool:
    host = urlsplit(url).hostname
    return bool(host) and host_allowed(host, allowlist)


def address_blocked(address: str) -> bool:
    """True for any address that is not globally routable: private, loopback, link-local (169.254.0.0/16 including
    the cloud metadata address), unique local (fc00::/7 including fd00::/8), CGNAT, multicast and reserved ranges."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast
