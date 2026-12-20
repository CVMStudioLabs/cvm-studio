"""Simulator inputs and export of acknowledged changes as replay traces."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk


class Instruments:
    def __init__(self, app, menu):
        self.app = app
        self.table = ttk.Treeview(app.logs, columns=('value', 'range'), height=5)
        self.table.heading('#0', text='I²C input')
        self.table.heading('value', text='Value')
        self.table.heading('range', text='Range')
        self.table.column('#0', width=218)
        self.table.column('value', width=88)
        self.table.column('range', width=125)
        self.table.bind('<Double-1>', self.adjust)
        self.table.bind('<Return>', self.adjust)
        app.logs.add(self.table, text='Inputs')
        sim = tk.Menu(menu, tearoff=False)
        menu.add_cascade(label='Simulator', menu=sim)
        from studio_commands import popup
        popup(self.table, sim)
        sim.add_command(label='GPIO input pins…', command=self.pins)
        for label, cmd in [('Advance milliseconds…', 'advance'), ('GPIO input mask…', 'gpio'),
                           ('Inject event…', 'event')]:
            sim.add_command(label=label, command=lambda c=cmd: self.inject(c))
        for cmd in ('devices', 'events', 'history'):
            sim.add_command(label=cmd.capitalize(), command=lambda c=cmd: app.send(c))
        sim.add_command(label='Save input trace…', command=self.save)
        sim.add_command(label='Save combined replay…', command=lambda: self.save(True))
        self.history = tk.Menu(sim, tearoff=False)
        sim.add_cascade(label='Previous unsaved recordings', menu=self.history)
        self.pending = []
        self.scenario = []
        self.rows = []
        self.dirty = False
        self.folder = None
        self.enabled = tk.BooleanVar(value=True)
        self.bar = ttk.Frame(app.sim)
        ttk.Checkbutton(self.bar, text='Record inputs', variable=self.enabled).pack(side='left')
        self.count = ttk.Button(self.bar, text='Save (0)', command=self.save)
        self.count.pack(side='right')
        self.reset()

    def reset(self):
        self.mask = self.time = 0
        self.table.delete(*self.table.get_children())
        session = self.app.session
        if self.folder and (not session or not session.project or session.path != self.folder):
            self.begin(None)

    def begin(self, path, restart=False):
        """Keep each clock epoch separate. Retain unsaved sessions in memory."""
        if self.dirty:
            self.pending.append((self.folder, self.rows, self.scenario))
        self.folder = path
        self.rows = []
        self.dirty = False
        if not restart:
            self.scenario = []
        self.refresh()

    def refresh(self):
        self.count.configure(text='Save (%d)%s' % (len(self.rows), ' *' if self.dirty else ''))
        self.history.delete(0, 'end')
        for child in self.history.winfo_children():
            child.destroy()
        for index, entry in enumerate(self.pending):
            group = tk.Menu(self.history, tearoff=False)
            self.history.add_cascade(label='%d · %s · %d inputs' %
                                     (index + 1, entry[0].parent.name, len(entry[1])), menu=group)
            group.add_command(label='Save inputs…', command=lambda e=entry: self.save(False, e))
            group.add_command(label='Save combined replay…', command=lambda e=entry: self.save(True, e))

    def confirm_exit(self):
        if not (self.pending or self.dirty):
            return True
        answer = messagebox.askyesnocancel('Unsaved simulator inputs',
            'Save interactive inputs before quitting? Choose No to discard unsaved recordings.')
        if answer is not True:
            return answer is False
        for entry in list(self.pending):
            if not self.save(False, entry):
                return False
        return not self.dirty or self.save()

    def record(self, line):
        line = ' '.join(line.split())
        if line in ('restart', 'run'):
            self.begin(self.folder, restart=True)
            return
        if not self.enabled.get():
            return
        if line.startswith('temperature '):
            number = int(line.split()[1])
            line = ('control 0x48 temperature16 %d' % (number * 16)
                    if 'tmp102' in self.app.session.plan.devices else 'control 0x4c temperature %d' % number)
        if line.startswith(('control ', 'gpio ', 'event ')):
            if len(self.rows) == 256:
                self.begin(self.folder, restart=True)
            self.rows.append('%d %s' % (self.time, line[8:] if line.startswith('control ') else line))
            self.dirty = True
            self.count.configure(text='Save (%d) *' % len(self.rows))
            if len(self.rows) == 256:
                self.enabled.set(False)
                messagebox.showwarning('Recording paused', '256 changes recorded. Save before starting a new trace.')

    def update(self, line):
        address, name, current, low, high, units = line.split(' ', 5)
        devices = {'0x48': 'TMP102', '0x4c': 'EMC2101', '0x50': 'Register bank',
                   '0x3c': 'SSD1306', '0x3d': 'SSD1306'}
        label = devices.get(address, '') + ' ' + address + ' '
        if name in ('temperature', 'temperature16'):
            scale = 16 if name == 'temperature16' else 1
            display = '%g °C' % (int(current)/scale)
            bounds = '%g … %g °C' % (int(low)/scale, int(high)/scale)
            label += 'Temperature'
        elif name in ('online', 'timeout'):
            label += 'Connected' if name == 'online' else 'Timeout'
            display = 'Yes' if int(current) else 'No'
            bounds = 'Toggle'
        else:
            label += name
            display, bounds = current, '%s … %s %s' % (low, high, units)
        self.table.insert('', 'end', text=label, values=(display, bounds),
                          tags=(address, name, current, low, high))

    def adjust(self, event):
        row = self.table.identify_row(event.y) if event.type == tk.EventType.ButtonPress else self.table.focus()
        if not row or not self.app.can_inject():
            return
        address, name, current, low, high = self.table.item(row, 'tags')
        if name in ('online', 'timeout'):
            value = 1 - int(current)
        elif name == 'temperature16':
            degrees = simpledialog.askfloat('TMP102', 'Temperature °C in steps of 0.0625',
                                             minvalue=-40, maxvalue=125, initialvalue=int(current)/16)
            if degrees is None:
                return
            if not (degrees * 16).is_integer():
                self.app.status.set('Use steps of 0.0625 °C')
                return
            value = int(degrees * 16)
        else:
            value = simpledialog.askinteger('Device input', self.table.item(row, 'text'),
                                            minvalue=int(low), maxvalue=int(high), initialvalue=int(current))
        if value is not None:
            self.app.send('control %s %s %d' % (address, name, value))

    def pins(self):
        if not self.app.can_inject():
            self.app.status.set('Pause a board simulator first')
            return
        dialog = tk.Toplevel(self.app.root)
        dialog.title('Virtual GPIO inputs')
        dialog.transient(self.app.root)
        bits = []
        for pin in range(32):
            var = tk.BooleanVar(dialog, bool(self.mask & (1 << pin)))
            bits.append(var)
            ttk.Checkbutton(dialog, text='GP%d' % pin, variable=var).grid(
                row=pin // 4, column=pin % 4, padx=6, pady=4)

        def apply():
            mask = sum(1 << i for i, bit in enumerate(bits) if bit.get())
            dialog.destroy()
            self.app.send('gpio ' + hex(mask))

        ttk.Button(dialog, text='Apply high pins', command=apply).grid(row=8, columnspan=4, pady=8)
        dialog.grab_set()

    def inject(self, command):
        if not self.app.can_inject():
            self.app.status.set('Pause a board simulator first')
            return
        prompt = {'advance': 'Milliseconds', 'event': 'Kind source value', 'gpio': 'GPIO mask'}
        args = simpledialog.askstring('Simulator', prompt[command])
        if args:
            self.app.send(command + ' ' + args.strip())

    def save(self, combined=False, previous=None):
        project, rows, scenario = previous or (self.folder, self.rows, self.scenario)
        if not rows:
            self.app.status.set('No recorded inputs')
            return False
        changes = (scenario if combined else []) + rows
        if len(changes) > 256:
            messagebox.showerror('Trace export', 'Combined trace exceeds 256 changes. Save inputs separately.')
            return False
        # Stable ordering applies the original scenario before edits at the same time.
        changes.sort(key=lambda row: int(row.split()[0]))
        path = filedialog.asksaveasfilename(initialdir=project.parent,
                    defaultextension='.trace', initialfile='combined.trace' if combined else 'inputs.trace')
        if not path:
            return False
        try:
            Path(path).write_text('\n'.join(changes) + '\n', encoding='utf-8')
        except OSError as error:
            messagebox.showerror('Trace export', str(error))
            return False
        if previous:
            self.pending = [entry for entry in self.pending if entry is not previous]
        else:
            self.dirty = False
        self.refresh()
        self.app.status.set('Saved %d input changes' % len(changes))
        return True
