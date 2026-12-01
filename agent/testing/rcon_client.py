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
  * the Source-RCON spec describes an EMPTY type-0 packet as the terminator,
    but the vanilla 1.21.1 server this rig talks to does NOT send it: it sends
    its reply packet(s) and then goes silent (proven by an in-pod raw capture
    12-01 — `time query daytime` yields one type-0 packet and no trailer). So
    completion is detected by terminator OR trailing silence, never by the
    terminator alone; see `command()`.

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


def command(sock: socket.socket, cmd: str, request_id: int = 2,
            settle: float = 0.4) -> str:
    """Run one command and return its full output.

    Completion is detected WITHOUT depending on the empty type-0 terminator.
    A live trace of the vanilla 1.21.1 server (12-01, in-pod raw capture) shows
    it answers `time query daytime` with exactly ONE non-empty type-0 packet and
    then goes silent — it never sends the empty trailer the Source-RCON spec
    describes. The old loop waited for that trailer forever and hung to the
    socket timeout on every command, which read as "the RCON handler never
    replied" even though the reply had already arrived. So the loop ends on the
    FIRST of:

      * an empty type-0 packet (the spec's terminator, still honoured for any
        server that does send it);
      * a packet carrying a different request id (the next reply on the wire,
        not ours);
      * socket silence / EOF AFTER at least one packet (the reply ended, the
        server simply has nothing more to say).

    Silence before any packet is still an error: the server never answered, and
    returning "" there would be the forbidden confusion of "could not read"
    with "the world says false".

    `settle` is the wait for a FOLLOW-UP packet once the first packet has
    arrived. It must be short: the real reply is a single packet followed by
    silence, so waiting the full socket timeout to discover the silence would
    cost `timeout` seconds PER COMMAND — which, for a batch like a clear-area
    scan's hundreds of `execute if block` reads in one exec, blows the exec
    budget and looks exactly like a stall (12-01 smoke2: it did). The FIRST
    packet keeps the socket's own timeout, since that wait is the genuine
    "server did not answer" case and is the only one worth a long wait.
    """
    orig_timeout = sock.gettimeout()
    sock.sendall(_packet(request_id, SERVERDATA_EXECCOMMAND, cmd))
    parts = []
    try:
        while True:
            # First packet: wait the socket's full timeout (a real no-answer).
            # After that: only a short settle, because the reply is the packets
            # that already arrived and the server then goes silent.
            sock.settimeout(orig_timeout if not parts else settle)
            try:
                rid, ptype, body = _read_packet(sock)
            except (socket.timeout, TimeoutError):
                if parts:
                    break        # silence after a reply = the reply is complete
                raise            # nothing at all: let the caller see UNREAD
            except RconError as e:
                # A stub/closed stream ends the same way a real idle socket does:
                # "closed after 0 of 4 bytes" mid-frame was the old hang's twin.
                if parts and "closed after" in str(e):
                    break
                raise
            if rid != request_id:
                # Another command's reply is already queued ahead of this one.
                # Treat it as end-of-reply rather than appending (or raising on) it.
                break
            if ptype != SERVERDATA_RESPONSE_VALUE:
                # Some servers interleave; anything not a response to this command
                # is a protocol surprise, not output to keep.
                raise RconError(f"unexpected packet type {ptype} while reading {cmd!r}")
            if body == "":
                break            # the spec's explicit terminator
            parts.append(body)
    finally:
        sock.settimeout(orig_timeout)
    return "".join(parts)

