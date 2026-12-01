"""RCON client: frame correctness, login, and the error-vs-empty distinction.

The whole point of this module is that "could not read the world" must never
be mistaken for "the world says the condition is false". So every test here is
about a frame or a failure path, not about a pretty-printed response: a stub
socket drives the real `connect`/`command` decode, so the bytes-on-the-wire
contract is what is tested, not a twin of it (see test-the-path-not-a-twin-of-it).
"""
import pathlib
import socket
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rcon_client as R


def frame(request_id, ptype, body):
    """The exact bytes a server sends for one packet."""
    payload = struct.pack("<ii", request_id, ptype) + body.encode() + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


class StubSock:
    """A socket whose recv replays bytes, and whose sendall records packets."""

    def __init__(self, incoming: bytes):
        self._buf = bytearray(incoming)
        self.sent = []
        self.closed = False

    def recv(self, n):
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, t):
        self.timeout = t

    def gettimeout(self):
        return getattr(self, "timeout", None)

    def close(self):
        self.closed = True


def _decode_packet(raw: bytes):
    (length,) = struct.unpack("<i", raw[:4])
    payload = raw[4:4 + length]
    rid, ptype = struct.unpack("<ii", payload[:8])
    body = payload[8:-2]
    assert payload[-2:] == b"\x00\x00", "packet must end with two NULs"
    return rid, ptype, body.decode()


class TestFrame(unittest.TestCase):
    def test_length_counts_everything_after_itself(self):
        raw = R._packet(1, R.SERVERDATA_AUTH, "pw")
        (length,) = struct.unpack("<i", raw[:4])
        self.assertEqual(length, len(raw) - 4)
        self.assertEqual(raw[-2:], b"\x00\x00")

    def test_round_trips_through_the_decoder(self):
        raw = R._packet(7, R.SERVERDATA_EXECCOMMAND, "list")
        self.assertEqual(_decode_packet(raw), (7, R.SERVERDATA_EXECCOMMAND, "list"))


class TestLogin(unittest.TestCase):
    def _connect(self, incoming, password="pw"):
        sock = StubSock(incoming)
        saved = socket.create_connection
        socket.create_connection = lambda *a, **k: sock
        try:
            return R.connect(password=password), sock
        finally:
            socket.create_connection = saved

    def test_accepts_a_leading_empty_packet_then_the_auth_response(self):
        # Some servers emit an empty type-0 before the auth response; the login
        # must keep reading, not trust the first packet.
        incoming = frame(1, R.SERVERDATA_RESPONSE_VALUE, "") + \
            frame(1, R.SERVERDATA_AUTH_RESPONSE, "")
        sock, _ = self._connect(incoming)
        self.assertFalse(sock.closed)

    def test_wrong_password_raises(self):
        # A failed login is answered with id -1. That must raise, never return
        # a socket the caller would then issue commands on.
        incoming = frame(1, R.SERVERDATA_RESPONSE_VALUE, "") + \
            frame(-1, R.SERVERDATA_AUTH_RESPONSE, "")
        with self.assertRaises(R.RconError) as cm:
            self._connect(incoming)
        self.assertIn("-1", str(cm.exception))

    def test_empty_password_is_refused_before_connecting(self):
        with self.assertRaises(R.RconError):
            R.connect(password="")

    def test_login_with_no_answer_raises_and_closes(self):
        sock = StubSock(b"")
        saved = socket.create_connection
        socket.create_connection = lambda *a, **k: sock
        try:
            with self.assertRaises(R.RconError):
                R.connect(password="pw")
        finally:
            socket.create_connection = saved
        self.assertTrue(sock.closed)


class TimeoutStubSock(StubSock):
    """Same as StubSock, but recv on an empty buffer raises socket.timeout.

    This is what a REAL idle socket does: after the server's last packet it
    blocks and the socket timeout fires. StubSock returns b'' (which reads as a
    clean EOF), so both endings must be exercised.
    """

    def recv(self, n):
        if not self._buf:
            raise socket.timeout("timed out")
        return super().recv(n)


class TestCommand(unittest.TestCase):
    def _run(self, incoming, cmd="execute if block 0 0 0 minecraft:air",
             sock_cls=StubSock):
        sock = sock_cls(incoming)
        return R.command(sock, cmd), sock

    def test_multi_part_output_concatenates_until_the_terminator(self):
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "line1\n") + \
            frame(2, R.SERVERDATA_RESPONSE_VALUE, "line2\n") + \
            frame(2, R.SERVERDATA_RESPONSE_VALUE, "")
        out, _ = self._run(incoming)
        self.assertEqual(out, "line1\nline2\n")

    def test_a_single_empty_terminator_means_empty_output_not_an_error(self):
        # The command ran and said nothing. That is a real reading of "".
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "")
        out, _ = self._run(incoming)
        self.assertEqual(out, "")

    def test_single_nonempty_packet_then_silence_returns_it(self):
        # THE BUG (12-01): vanilla sends one type-0 packet and NO empty
        # terminator. The old loop blocked on the missing trailer and timed out;
        # this must return the reply. Driven through a real-idle (timeout) sock.
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "The time is 23\n")
        for cls in (StubSock, TimeoutStubSock):
            with self.subTest(sock=cls.__name__):
                out, _ = self._run(incoming, sock_cls=cls)
                self.assertEqual(out, "The time is 23\n")

    def test_multipart_then_silence_no_terminator_concatenates(self):
        # Same defect for a multi-packet reply that never sends a terminator.
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "a\n") + \
            frame(2, R.SERVERDATA_RESPONSE_VALUE, "b\n")
        out, _ = self._run(incoming, sock_cls=TimeoutStubSock)
        self.assertEqual(out, "a\nb\n")

    def test_silence_with_no_packet_at_all_still_raises(self):
        # The server never answered. Returning "" would be "could not read" read
        # as "the world says false" — the exact confusion the module forbids.
        for cls in (StubSock, TimeoutStubSock):
            with self.subTest(sock=cls.__name__):
                with self.assertRaises((R.RconError, socket.timeout, TimeoutError)):
                    self._run(b"", sock_cls=cls)

    def test_a_packet_for_another_request_ends_this_reply(self):
        # A different request id is the next reply, not ours: stop and keep
        # only our own body, rather than appending a foreign line or raising.
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "ours\n") + \
            frame(99, R.SERVERDATA_RESPONSE_VALUE, "theirs\n")
        out, _ = self._run(incoming, sock_cls=TimeoutStubSock)
        self.assertEqual(out, "ours\n")

    def test_unexpected_packet_type_raises(self):
        # Anything that is not a response value for OUR id while awaiting
        # output is a protocol surprise, not text to keep.
        incoming = frame(2, R.SERVERDATA_AUTH_RESPONSE, "surprise")
        with self.assertRaises(R.RconError):
            self._run(incoming)

    def test_malformed_length_raises_instead_of_allocating(self):
        # A desynced stream can present a tiny or absurd length. Either must be
        # a named error, not a read of that many bytes off the wire.
        #
        # The truncation path would ALSO raise, so a bare length with no body
        # cannot prove this guard. Supply enough trailing bytes that the read
        # would succeed, leaving the length sanity check as the only thing
        # that can reject the frame.
        for bad in (4, (1 << 22) + 1):
            with self.subTest(length=bad):
                incoming = struct.pack("<i", bad) + b"\x00" * 64
                sock = StubSock(incoming)
                with self.assertRaises(R.RconError) as cm:
                    R.command(sock, "execute if block 0 0 0 minecraft:air")
                self.assertIn("length", str(cm.exception))
                # The guard fired before any per-frame read was attempted.
                self.assertNotIn("closed after", str(cm.exception))

    def test_truncated_stream_raises_not_empty(self):
        # The server dies mid-packet. Returning "" here would be the exact
        # confusion this module forbids: "silence" read as "condition false".
        incoming = frame(2, R.SERVERDATA_RESPONSE_VALUE, "abc")[:-3]
        with self.assertRaises(R.RconError):
            self._run(incoming)


class TestSettleIsShortOverARealSocket(unittest.TestCase):
    """The reply must end in ~settle, NOT in the full socket timeout.

    12-01 smoke2: clear_area scanned a whole volume with hundreds of
    `execute if block` reads in one exec. Vanilla answers each with ONE packet
    then silence. If `command` discovered that silence by waiting the socket's
    full timeout, every read cost `timeout` seconds and the batch blew the exec
    budget — a stall indistinguishable from a dead RCON handler. This drives
    the REAL `command` over a REAL loopback socket whose peer sends one packet
    and then HOLDS the connection open (never closes), so only the settle
    window can end the read. Assert wall time is near settle, far under the
    socket timeout.
    """

    def test_single_packet_reply_ends_in_settle_not_timeout(self):
        import threading
        import time

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        host, port = srv.getsockname()
        reply = frame(2, R.SERVERDATA_RESPONSE_VALUE, "The time is 5\n")
        held = threading.Event()

        def server():
            conn, _ = srv.accept()
            try:
                conn.recv(1024)                 # swallow the request frame
                conn.sendall(reply)             # one packet ...
                held.wait(3.0)                  # ... then SILENCE, socket open
            finally:
                conn.close()

        th = threading.Thread(target=server, daemon=True)
        th.start()
        try:
            cli = socket.create_connection((host, port), timeout=5.0)
            t0 = time.monotonic()
            out = R.command(cli, "time query daytime", settle=0.4)
            elapsed = time.monotonic() - t0
            cli.close()
        finally:
            held.set()
            th.join(1.0)
            srv.close()

        self.assertEqual(out, "The time is 5\n")
        # Settle is 0.4 s and the socket timeout is 5 s. A regression to
        # "wait the full socket timeout" would take ~5 s; this must be well under.
        self.assertLess(elapsed, 2.0,
                        f"single-packet reply took {elapsed:.2f}s — settle window "
                        "is not ending the read early (batch reads would stall)")


if __name__ == "__main__":
    unittest.main()
