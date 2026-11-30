"""RCON client for world-state checks the criteria grammar cannot express.

Task 4.1 asks for success checks that are properties of the world, not of the
bot's claims: "is this 5x5x5 volume clear", "is there a chest holding the
items", "is it night and is the bot alive". `criteria_eval` reads inventory,
position, a single block, dimension, kills and result text; it cannot scan a
volume or read a container's contents. RCON can, so this module speaks the
protocol from inside the eval pod.

Why hand-rolled rather than a library: the agent image has `socket` and no
rcon client (probed: `import rcon` and `import mcrcon` both MISSING). The
protocol is small and fixed, and adding a dependency to the agent image would
change the image under evaluation for the sake of the harness.

Protocol facts this depends on (Minecraft RCON / Source RCON):
  * a packet is: int32 length, int32 request id, int32 type, body, two NULs;
    `length` counts every byte AFTER itself;
  * type 3 is a login, answered by type 2 with the SAME request id on success
    and -1 on a bad password;
  * type 2 is a command, answered by type 0, possibly in several packets;
  * an EMPTY type-0 packet is the terminator, so a command's output is
    everything received before it.

A connection failure, an auth rejection and a silence all mean "no reading",
and each raises rather than returning an empty string: a world-state check
that treats "could not ask" as "condition false" would report a bot failure
for a harness fault, which is the one confusion this feature exists to avoid.
"""

import socket
import struct

SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0

DEFAULT_PORT = 25575
DEFAULT_TIMEOUT = 10


class RconError(RuntimeError):
    """No reading was obtained. Never a stand-in for an empty result."""


def _packet(request_id: int, ptype: int, body: str) -> bytes:
    payload = struct.pack("<ii", request_id, ptype) + body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise RconError(
                f"connection closed after {len(buf)} of {n} bytes — the server "
                "stopped mid-packet")
        buf += chunk
    return buf


def _read_packet(sock: socket.socket):
    """One packet: (request_id, type, body). Raises RconError if it is short."""
    (length,) = struct.unpack("<i", _recv_exact(sock, 4))
    # 4 id + 4 type + body + 2 NULs, so a length below 10 is a malformed frame,
    # and an absurd one is a desync rather than a packet to allocate.
    if length < 10 or length > 1 << 22:
        raise RconError(f"malformed packet length {length} — stream is desynced")
    raw = _recv_exact(sock, length)
    request_id, ptype = struct.unpack("<ii", raw[:8])
    body = raw[8:-2].decode("utf-8", "replace")
    return request_id, ptype, body


def connect(host: str = "127.0.0.1", port: int = DEFAULT_PORT,
            password: str = "", timeout: int = DEFAULT_TIMEOUT) -> socket.socket:
    """Log in and return the authenticated socket. Raises RconError on refusal."""
    if not password:
        raise RconError(
            "no RCON password supplied — refusing to send an empty one, because "
            "the server would reject it and the caller would read that as a "
            "world property")
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        raise RconError(f"cannot reach RCON at {host}:{port}: {e}") from e
    sock.settimeout(timeout)
    try:
        sock.sendall(_packet(1, SERVERDATA_AUTH, password))
        request_id, ptype, _ = _read_packet(sock)
        # A failed login answers with id -1; a success echoes the request id.
        # Some servers also emit an empty type-0 first, so read until the auth
        # response rather than trusting the first packet.
        for _ in range(3):
            if ptype == SERVERDATA_AUTH_RESPONSE and request_id == 1:
                return sock
            if request_id == -1:
                raise RconError("RCON rejected the password (id -1)")
            request_id, ptype, _ = _read_packet(sock)
        raise RconError("RCON never answered the login with an auth response")
    except Exception:
        sock.close()
        raise


def command(sock: socket.socket, cmd: str, request_id: int = 2) -> str:
    """Run one command and return everything before the empty terminator."""
    sock.sendall(_packet(request_id, SERVERDATA_EXECCOMMAND, cmd))
    parts = []
    while True:
        rid, ptype, body = _read_packet(sock)
        if ptype != SERVERDATA_RESPONSE_VALUE:
            # Some servers interleave; anything that is not a response to this
            # command is a protocol surprise, not output to keep.
            raise RconError(f"unexpected packet type {ptype} while reading {cmd!r}")
        if body == "":
            break
        parts.append(body)
    return "".join(parts)
