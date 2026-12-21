"""Single-owner MON1 client, shared by Studio and cvmctl."""
import os
from pathlib import Path
import queue
import subprocess
import threading


class MonitorError(Exception):
    """The monitor rejected a request or the transport failed."""


def fingerprint(data):
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


class Client:
    """Own one local peer. Issue requests sequentially from one worker."""

    def __init__(self, tools, flash, timeout=5, oled=0x3c):
        exe = Path(tools) / ("cvmmon.exe" if os.name == "nt" else "cvmmon")
        self.timeout = timeout
        self.serial = 0
        self.replies = queue.Queue()
        self.process = subprocess.Popen(
            [str(exe.resolve()), "--protocol", "--recovery", "--flash", str(flash)] +
            (["--ssd1306=0x3d"] if oled == 0x3d else []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            for line in self.process.stdout:
                self.replies.put(line)
        finally:
            self.replies.put(b"")

    def close(self):
        if self.process.stdin.closed:
            return
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def request(self, verb, *args):
        fields = [verb.upper(), *map(str, args)]
        if any(not s or not s.isascii() or not s.isprintable() or " " in s
               for s in fields):
            raise MonitorError("Expected printable ASCII tokens without spaces")
        self.serial += 1
        tag = f"MON1:{self.serial}"
        line = " ".join([tag, *fields])
        if len(line) >= 640:
            raise MonitorError("Request too long")
        try:
            self.process.stdin.write((line + "\n").encode())
            self.process.stdin.flush()
            raw = self.replies.get(timeout=self.timeout)
            key, result, payload = raw.decode("ascii").rstrip("\r\n").split(" ", 2)
            if key != tag or result not in ("OK", "ERR"):
                raise ValueError("unexpected reply")
            text = bytes.fromhex(payload).decode("ascii")
        except (OSError, ValueError, queue.Empty) as exc:
            self.close()
            raise MonitorError("Monitor unavailable, busy or invalid reply") from exc
        if result == "ERR":
            raise MonitorError(text)
        return text

    def upload(self, file, name=None):
        path = Path(file)
        with path.open("rb") as source:
            data = source.read(131073)
        if not 0 < len(data) <= 131072:
            raise MonitorError("Expected 1 to 131072 bytes")
        name = name or path.stem
        self.request("BEGIN", name, len(data), fingerprint(data))
        try:
            for offset in range(0, len(data), 256):
                self.request("WRITE", offset, data[offset:offset+256].hex())
            self.request("COMMIT")
        except MonitorError:
            if not self.process.stdin.closed:
                self.request("CANCEL")
            raise
        return name

    def read(self):
        return bytes.fromhex(self.request("READ")[5:])
