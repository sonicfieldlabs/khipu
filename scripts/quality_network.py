"""Candidate quality environment: no network beyond fixture-bound loopback."""

import ipaddress
import socket

_bound = set()
_bind, _connect, _connect_ex, _resolve = (
    socket.socket.bind,
    socket.socket.connect,
    socket.socket.connect_ex,
    socket.getaddrinfo,
)


def _local(host):
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _guard_bind(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not _local(address[0]):
        raise ConnectionRefusedError("fixture environment rejects non-loopback listeners")
    result = _bind(sock, address)
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        _bound.add(sock.getsockname()[1])
    return result


def _check(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and (
        not _local(address[0]) or address[1] not in _bound
    ):
        raise ConnectionRefusedError("fixture environment rejects non-fixture network")


def _guard_connect(sock, address):
    _check(sock, address)
    return _connect(sock, address)


def _guard_connect_ex(sock, address):
    _check(sock, address)
    return _connect_ex(sock, address)


def _guard_resolve(host, *args, **kwargs):
    if host is not None and not _local(host):
        raise socket.gaierror("fixture environment rejects external DNS")
    return _resolve(host, *args, **kwargs)


socket.socket.bind = _guard_bind
socket.socket.connect = _guard_connect
socket.socket.connect_ex = _guard_connect_ex
socket.getaddrinfo = _guard_resolve
