"""Hosted or USB Pico 2 monitor. Only the Tk thread owns widgets and editor state."""
import codecs
import queue
import re
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from cvmproject import BIN, user_directory
from studio_monitor_client import Client, MonitorError


def serve(commands, results, flash, oled, port=None):
    """Serialize transfers, execution and console polling on a single connection."""
    try:
        if not port:
            flash.parent.mkdir(parents=True, exist_ok=True)
        with Client(BIN, flash, oled=oled, port=port) as client:
            while True:
                item = commands.get()
                if item is None:
                    return
                op, args, image = item
                try:
                    if image:
                        client.upload(image, args[0], ram=args[0] == "-")
                    text = client.request(op, *args) if op else ""
                    status = client.request("STATUS")
                    output = bytearray()
                    for _ in range(16):
                        data = client.read()
                        if not data:
                            break
                        output.extend(data)
                    directory = client.request("DIR").splitlines()[:-1]
                    results.put((text, status, output, directory))
                except MonitorError as exc:
                    if client.closed:
                        raise
                    results.put(str(exc))
    except (MonitorError, OSError) as exc:
        results.put(("Disconnected. " + str(exc),))


def show(app, usb=False):
    """Require explicit device selection before opening a physical monitor."""
    window = getattr(app, "monitor", None)
    if window and window.winfo_exists():
        window.lift()
        if bool(window.port) != usb:
            messagebox.showinfo("Monitor", "Close the current monitor before switching targets.",
                                parent=window)
        return
    port = None
    if usb:
        port = simpledialog.askstring("Pico 2 USB monitor",
                                      "Serial port (e.g. /dev/ttyACM0, /dev/cu.usbmodem… or COM4)",
                                      parent=app.root)
        if not port or not port.strip():
            return
        port = port.strip()
    app.monitor = MonitorWindow(app, port)


class MonitorWindow(tk.Toplevel):
    """Build and deploy the current program, or operate existing slots."""

    def __init__(self, app, port=None):
        super().__init__(app.root)
        self.app = app
        self.port = port
        self.title("Pico 2 USB monitor" if port else "Hosted monitor · Pico 2 simulator")
        self.transient(app.root)
        self.commands, self.results = queue.Queue(), queue.Queue()
        self.busy = self.closed = self.playing = False
        self.polling = False
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.flash = user_directory() / "monitor.flash"
        plan = app.session.plan if app.session else None
        self.oled = 0x3d if not self.port and plan and "--ssd1306=0x3d" in plan.options else 0x3c
        name = plan.sources[0].stem if plan else "app"
        self.name = tk.StringVar(self, re.sub("[^A-Za-z0-9_-]", "_", name)[:31])
        self.state_text = tk.StringVar(self, "Connecting…")
        self.buttons = {}
        box = ttk.Frame(self, padding=12)
        box.pack(fill="both", expand=True)
        self.ram = tk.BooleanVar(self, bool(port))
        if port:
            ttk.Label(box, text="Physical Pico 2   ·   Cortex-M33   ·   " + port).pack(anchor="w")
            ttk.Checkbutton(box, variable=self.ram,
                            text="Build into RAM only (uncheck to install in flash)").pack(anchor="w")
        else:
            ttk.Label(box, text="Hosted Pico 2   ·   TMP102 at 25 °C   ·   SSD1306 at 0x%02x" %
                      self.oled).pack(anchor="w")
            ttk.Label(box, text=str(self.flash)).pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="Application").pack(side="left")
        self.names = ttk.Combobox(row, textvariable=self.name, width=20)
        self.names.pack(side="left", padx=6)
        for label, verb in [("Build & run", "RUN"), ("Build & debug", "DEBUG")]:
            self.button(row, label, lambda verb=verb: self.build(verb))
        self.slots = tk.StringVar(self)
        ttk.Label(box, textvariable=self.slots).pack(anchor="w", pady=6)
        for actions in (("Run", "Debug", "Pause", "Continue", "Step", "Regs", "Stop"),
                        ("Verify", "Autorun", "Disable autorun", "Reboot", "Delete")):
            row = ttk.Frame(box)
            row.pack(fill="x", pady=2)
            for label in actions:
                self.button(row, label, lambda label=label: self.action(label))
        self.console = ScrolledText(box, width=78, height=13, wrap="word", state="disabled")
        self.console.pack(fill="both", expand=True, pady=8)
        ttk.Label(box, textvariable=self.state_text, wraplength=660).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Command").pack(side="left")
        self.entry = ttk.Entry(row)
        self.entry.pack(side="left", expand=True, fill="x", padx=6)
        self.entry.bind("<Return>", self.send)
        self.button(row, "Send", self.send)
        ttk.Label(box, text="Try STATUS, BREAK 12, REGS or INPUT 410a. Close to disconnect.").pack(anchor="w")
        self.bind("<Destroy>", self.disconnect)
        threading.Thread(target=serve, args=(self.commands, self.results, self.flash,
                                             self.oled, port), daemon=True).start()
        self.submit("INFO")
        self.after(40, self.poll)

    def button(self, row, label, callback):
        button = ttk.Button(row, text=label, command=callback)
        button.pack(side="left", padx=2)
        self.buttons[label] = button

    def write(self, text):
        self.console.configure(state="normal")
        self.console.insert("end", text)
        if self.console.compare("end-1c", ">", "1.0 + 131072 chars"):
            self.console.delete("1.0", "end-1c - 98304 chars")
        if self.console.compare("end", ">", "1000.0"):
            self.console.delete("1.0", "100.0")
        self.console.see("end")
        self.console.configure(state="disabled")

    def disconnect(self, event):
        if event.widget is self:
            self.closed = True
            self.commands.put(None)

    def build(self, verb):
        if self.closed:
            return
        if self.busy or self.app.job or self.playing:
            self.state_text.set("Stop the guest and wait for the current job first.")
            return
        name = "-" if self.ram.get() else self.name.get()
        if not self.ram.get() and (not re.fullmatch("[a-zA-Z0-9_-]{1,31}", name) or name == "-"):
            self.state_text.set("Choose a simple application name (1–31 letters, digits, _ or -).")
            return
        plan = self.app.session.plan if self.app.session else None
        if not self.port and plan and "--ssd1306=0x3d" in plan.options and self.oled != 0x3d:
            self.state_text.set("Reopen the monitor to use this project’s OLED address.")
            return
        if not self.port and plan and "--ssd1306" in plan.options and self.oled != 0x3c:
            self.state_text.set("Reopen the monitor to use this project’s OLED address.")
            return
        if name in self.names.cget("values") and not messagebox.askyesno(
                "Replace application?", "Replace the installed copy of " + name + "?",
                parent=self):
            return
        self.app.start("build")
        if self.app.job:
            self.busy = True
            self.state_text.set("Building " + name + "…")
            self.app.job.monitor_done = lambda image: self.built(verb, name, image)
        else:
            self.state_text.set("Open a buildable project or source file first.")

    def built(self, verb, name, image):
        if self.closed:
            return
        self.busy = False
        if image:
            self.submit(verb, name, image=image)
        else:
            self.state_text.set("No upload. Check the Studio build log.")

    def action(self, label):
        if label == "Disable autorun":
            self.submit("AUTORUN", "-")
        elif label in ("Run", "Debug", "Verify", "Autorun", "Delete"):
            name = self.name.get()
            if label == "Delete" and not messagebox.askyesno(
                    "Delete application?", "Remove " + name + " from flash?", parent=self):
                return
            self.submit(label.upper(), name)
        else:
            self.submit(label.upper())

    def send(self, event=None):
        fields = self.entry.get().split()
        if fields and not self.busy:
            self.entry.delete(0, "end")
            self.submit(fields[0].upper(), *fields[1:])

    def submit(self, verb, *args, image=None):
        if self.busy:
            self.state_text.set("Waiting for the current request. Try again when it finishes.")
            return
        if not self.closed:
            self.busy = bool(verb)
            if not verb:
                self.polling = True
            self.commands.put((verb, args, image))

    def poll(self):
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            if self.playing and not self.busy and not self.polling:
                self.submit("")
        else:
            if self.polling:
                self.polling = False
            else:
                self.busy = False
            if isinstance(result, str):
                self.write("Error: " + result + "\n")
            elif len(result) == 1:
                self.state_text.set(result[0] + " Close and reopen the monitor.")
                self.closed = True
                for button in self.buttons.values():
                    button.configure(state="disabled")
                return
            else:
                text, status, data, directory = result
                self.state_text.set(status)
                self.playing = status.startswith("running ")
                self.names.configure(values=[line.split()[0] for line in directory])
                self.slots.set("Installed    " + ("     ".join(directory) or "No applications"))
                if text:
                    self.write(text + "\n")
                if data:
                    self.write(self.decoder.decode(data))
        self.after(80, self.poll)
