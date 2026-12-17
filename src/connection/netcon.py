"""Line-oriented CS2 network console transport, restricted to IPv4 loopback."""

import re
import select
import socket
import time
import uuid
from dataclasses import dataclass

HOST = "127.0.0.1"
MAX_RESPONSE_BYTES = 512 * 1024
DEMO_DISPLAY_ON_VALUES = {
    "spec_show_xray": 1,
    "sv_showimpacts": 2,
    "sv_grenade_trajectory_time_spectator": 3,
}
FLASH_OPACITY_SETTING = "r_spectator_flashbang_opacity"
FLASH_OPACITY_MIN = 0.2
FLASH_OPACITY_MAX = 1.0
DEMO_DISPLAY_SETTINGS = (*DEMO_DISPLAY_ON_VALUES, FLASH_OPACITY_SETTING)
NO_ARGS = {"demo_info", "demo_pause", "demo_resume", "demo_togglepause",
           "demo_timescale", "demo_marktick", "version", "snd_mute_losefocus", "cl_demo_predict"} | set(DEMO_DISPLAY_SETTINGS)
ARGUMENTS = {
    "demo_gototick": re.compile(r"[0-9]{1,10}"),
    "demo_timescale": re.compile(r"[0-9]{1,2}(?:\.[0-9]{1,3})?"),
    "playdemo": re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.dem"),
    "snd_mute_losefocus": re.compile(r"[01]"),
    "cl_demo_predict": re.compile(r"0"),
    FLASH_OPACITY_SETTING: re.compile(r"[01](?:\.[0-9]{1,3})?"),
    **{name: re.compile(f"0|{value}") for name, value in DEMO_DISPLAY_ON_VALUES.items()},
}
ABSOLUTE_DEMO = re.compile(r'playdemo "([A-Za-z]:/[^\\:*?"<>|;\x00-\x1f\x7f\u2028\u2029]+\.dem)"', re.I)


def validate_command(text):
    """Return one allowlisted command with well-defined arguments."""
    command = text.strip(" \t")
    match = ABSOLUTE_DEMO.fullmatch(command)
    if match and all(part not in {".", "..", ""} for part in match[1][3:].split("/")):
        return 'playdemo "' + match[1] + '"'
    parts = command.split(" ")
    name = parts[0]
    if len(parts) == 1 and name in NO_ARGS:
        return name
    if len(parts) == 2 and name in ARGUMENTS and ARGUMENTS[name].fullmatch(parts[1]):
        value = parts[1]
        if name == "demo_gototick" and int(value) > 2_147_483_647:
            raise ValueError("tick must be between 0 and 2147483647")
        if name == "demo_timescale" and not 0.05 <= float(value) <= 16:
            raise ValueError("speed must be between 0.05 and 16")
        if name == FLASH_OPACITY_SETTING and not FLASH_OPACITY_MIN <= float(value) <= FLASH_OPACITY_MAX:
            raise ValueError("spectator flash opacity must be between 0.2 and 1")
        return command
    raise ValueError("unknown command or invalid arguments; use :help")


class ProtocolError(OSError):
    """The stream stopped providing safely attributable replies."""


@dataclass(frozen=True)
class ConsoleLine:
    text: str
    received_at: float


@dataclass(frozen=True)
class Reply:
    lines: tuple[ConsoleLine, ...]
    sent_at: float
    ended_at: float

    @property
    def latency_ms(self):
        return (self.ended_at - self.sent_at) * 1000


def message_text(line):
    """Remove the optional leading console channel for known-pattern matching."""
    return re.sub(r"^\[[A-Za-z0-9_ /.-]+\]\s*", "", line.strip(), count=1)


class NetConsole:
    def __init__(self, port, timeout, on_bytes, on_unsolicited, on_send):
        self.port = port
        self.timeout = timeout
        self.on_bytes = on_bytes
        self.on_unsolicited = on_unsolicited
        self.on_send = on_send
        self.sock = None
        self.partial = bytearray()
        self.ready = False

    def connect(self):
        self.sock = socket.create_connection((HOST, self.port), timeout=self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def close(self):
        self.ready = False
        self.partial.clear()
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _read_lines(self, wait):
        sock = self.sock
        if sock is None:
            raise ProtocolError("not connected")
        readable, _, _ = select.select([sock], [], [], max(0, wait))
        if not readable:
            return ()
        data = sock.recv(8192)
        received_at = time.perf_counter()
        if not data:
            raise ProtocolError("TCP peer closed the connection")
        self.on_bytes(data, received_at)
        self.partial.extend(data)
        parts = self.partial.split(b"\n")
        self.partial = parts.pop()
        if len(self.partial) > MAX_RESPONSE_BYTES:
            raise ProtocolError("console line exceeds buffer limit")
        return tuple(
            ConsoleLine(part.rstrip(b"\r").decode("utf-8", errors="replace"), received_at)
            for part in parts
        )

    def idle(self, wait):
        for line in self._read_lines(wait):
            self.on_unsolicited(line)

    def handshake(self):
        self._exchange(None)
        self.ready = True

    def request(self, command):
        if not self.ready:
            raise ProtocolError("console has not answered the echo handshake")
        return self._exchange(validate_command(command))

    def _send(self, commands):
        sock = self.sock
        if sock is None:
            raise ProtocolError("not connected")
        sent_at = time.perf_counter()
        self.on_send(commands, sent_at)
        sock.sendall(("\n".join(commands) + "\n").encode("utf-8"))
        return sent_at

    def capture_unframed_info(self):
        """Send one read-only diagnostic and log bytes without attributing replies."""
        deadline = self._send(["demo_info"]) + self.timeout
        while (remaining := deadline - time.perf_counter()) > 0:
            self.idle(remaining)

    def _exchange(self, command):
        nonce = uuid.uuid4().hex
        start = "teamvoice_begin_" + nonce
        end = "teamvoice_end_" + nonce
        commands = [f"echo {start}"]
        if command is not None:
            commands.append(command)
        commands.append(f"echo {end}")
        sent_at = self._send(commands)
        deadline = sent_at + self.timeout

        started = False
        ended_at = None
        reply_lines = []
        response_size = 0
        while ended_at is None:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                stage = "end echo" if started else "begin echo"
                raise ProtocolError(f"timed out waiting for {stage}")
            for line in self._read_lines(remaining):
                message = message_text(line.text)
                if not started and message == start:
                    started = True
                elif started and ended_at is None and message == end:
                    ended_at = line.received_at
                elif started and ended_at is None:
                    response_size += len(line.text) + 1
                    if response_size > MAX_RESPONSE_BYTES:
                        raise ProtocolError("response exceeds buffer limit")
                    reply_lines.append(line)
                else:
                    self.on_unsolicited(line)
        return Reply(tuple(reply_lines), sent_at, ended_at)
