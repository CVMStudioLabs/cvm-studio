"""Single-owner MON1 client, shared by Studio and cvmctl."""
import os
from pathlib import Path
import queue
import subprocess
import threading
import time


class MonitorError(Exception):
    """The monitor rejected a request or the transport failed."""


def fingerprint(data):
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


class UsbPort:
    """One explicitly selected CDC port. No enumeration or reset pulses."""

    def __init__(self, port, timeout):
        self.timeout = timeout
        self.closed = False
        if os.name == "nt":
            try:
                import serial
            except ImportError as exc:
                raise MonitorError("Install pyserial to use USB on Windows") from exc
            self.device = serial.Serial(port, 115200, timeout=timeout, write_timeout=timeout)
        else:
            import fcntl
            import termios
            import tty
            self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                if not os.isatty(self.fd):
                    raise MonitorError("Select a serial terminal device")
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.original = termios.tcgetattr(self.fd)
                tty.setraw(self.fd, termios.TCSANOW)
                settings = termios.tcgetattr(self.fd)
                settings[2] |= termios.CLOCAL | termios.CREAD | termios.HUPCL
                settings[4] = settings[5] = termios.B115200
                termios.tcsetattr(self.fd, termios.TCSANOW, settings)
                termios.tcflush(self.fd, termios.TCIOFLUSH)
            except (OSError, termios.error, MonitorError) as exc:
                os.close(self.fd)
                raise MonitorError(f"Cannot configure {port}: {exc}") from exc

    def exchange(self, data):
        if self.closed:
            raise OSError("Disconnected")
        if os.name == "nt":
            self.device.write(data)
            reply = self.device.read_until(b"\n", 4200)
        else:
            import select
            end = time.monotonic() + self.timeout
            reply = bytearray()
            while data or not reply.endswith(b"\n"):
                left = end - time.monotonic()
                if left <= 0 or len(reply) >= 4200:
                    raise OSError("Incomplete USB reply")
                r, w, _ = select.select([] if data else [self.fd],
                                        [self.fd] if data else [], [], left)
                if w:
                    data = data[os.write(self.fd, data):]
                if r:
                    chunk = os.read(self.fd, 4200 - len(reply))
                    if not chunk:
                        raise OSError("USB disconnected")
                    reply.extend(chunk)
        if not reply.endswith(b"\n"):
            raise OSError("USB timeout")
        return bytes(reply)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if os.name == "nt":
            self.device.close()
        else:
            import termios
            try:
                termios.tcsetattr(self.fd, termios.TCSANOW, self.original)
            except (OSError, termios.error):
                pass
            os.close(self.fd)


class Client:
    """Own one hosted or USB peer. Issue requests sequentially from one worker."""

    def __init__(self, tools, flash, timeout=5, oled=0x3c, port=None):
        exe = Path(tools) / ("cvmmon.exe" if os.name == "nt" else "cvmmon")
        self.timeout = timeout
        self.serial = 0
        self.usb = None
        if port is not None:
            self.usb = UsbPort(port, timeout)
            try:
                if self.usb.exchange(b"SYNC\n").rstrip() != b"MON1 READY":
                    raise MonitorError("Expected a CVM MON1 monitor")
                if " pico2 Cortex-M33 " not in self.request("INFO"):
                    raise MonitorError("Expected Pico 2 Cortex-M33 firmware")
            except (OSError, MonitorError):
                self.close()
                raise
            return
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

    @property
    def closed(self):
        return self.usb.closed if self.usb else self.process.stdin.closed

    def close(self):
        if self.usb:
            self.usb.close()
            return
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
            data = (line + "\n").encode()
            if self.usb:
                raw = self.usb.exchange(data)
            else:
                self.process.stdin.write(data)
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

    def upload(self, file, name=None, ram=False):
        path = Path(file)
        with path.open("rb") as source:
            data = source.read(131073)
        if not 0 < len(data) <= 131072:
            raise MonitorError("Expected 1 to 131072 bytes")
        name = "temporary" if ram else name or path.stem
        self.request("BEGIN", name, len(data), fingerprint(data))
        try:
            for offset in range(0, len(data), 256):
                self.request("WRITE", offset, data[offset:offset+256].hex())
            self.request("STAGE" if ram else "COMMIT")
        except MonitorError:
            if not self.closed:
                self.request("CANCEL")
            raise
        return "-" if ram else name

    def read(self):
        return bytes.fromhex(self.request("READ")[5:])
