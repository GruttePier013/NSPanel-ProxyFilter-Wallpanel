"""Client addresses, forwarding headers and the local-network check."""

import ipaddress

from .const import FWD_HEADERS, HOP


def _ip(text):
    try:
        return ipaddress.ip_address(str(text).strip().split("%", 1)[0])     # "fe80::1%eth0" -> fe80::1
    except ValueError:
        return None


def is_local(ip):
    """Not a public internet address: private, loopback, link-local, CGNAT/Tailscale (100.64.0.0/10), ...
    IPv4-mapped IPv6 addresses (::ffff:192.168.1.5, from dual-stack sockets) are judged by their IPv4 part."""
    if ip is None:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return not (mapped or ip).is_global


def from_trusted_proxy(request, nets):
    ip = _ip(request.remote)
    return bool(ip and any(ip in n for n in nets))


def client_chain(request, nets):
    """Verified client address chain, client first. X-Forwarded-For is only honoured when the TCP peer is one of
    the configured trusted reverse proxies, and is read from the right: trusted proxy addresses are skipped, the
    first address that is not a trusted proxy is the client. Anything left of it was supplied by that client (it
    could be forged) and is dropped, as is the rest of the header after an entry that is not an IP address."""
    remote = request.remote or "?"
    if not (nets and from_trusted_proxy(request, nets)):
        return [remote]
    chain = [remote]
    for hop in reversed(request.headers.get("X-Forwarded-For", "").split(",")):
        ip = _ip(hop)
        if ip is None:
            break
        chain.insert(0, hop.strip())
        if not any(ip in n for n in nets):
            break
    return chain


def peer_of(request):
    nets = request.app["trusted_nets"]
    return client_chain(request, nets)[0] if nets and from_trusted_proxy(request, nets) else (request.remote or "?")


def upstream_headers(request):
    """Headers for Home Assistant: hop-by-hop and any client-supplied forwarding headers removed;
    the verified client chain is added when Home Assistant is set up for reverse proxies."""
    app = request.app
    h = {k: v for k, v in request.headers.items() if k.lower() not in HOP and k.lower() not in FWD_HEADERS}
    h.update(forward_headers(request))
    h["Host"] = app["up_host"]
    return h


def forward_headers(request):
    app = request.app
    if app["fwd"]["ok"]:
        return {"X-Forwarded-For": ", ".join(client_chain(request, app["trusted_nets"]))}
    return {}
