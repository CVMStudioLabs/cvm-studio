"""Process ownership and asynchronous debugger transport."""
import codecs
import os
from pathlib import Path
import queue
import subprocess
import threading

from studio_session import decode


class Job:
    """One build and optional guest. Only the Tk thread touches widgets."""
    def __init__(self, session, action, messages, input_data):
        self.input_data = input_data
        self.session, self.action, self.messages = session, action, messages
        self.cancelled = threading.Event()
        self.child = None
        self.arguments = ''
        self.interactive = False
        self.files = False
        self.sites = {}
        self.lines = queue.Queue(32)

    def stop(self):
        self.cancelled.set()
        if self.child and self.child.poll() is None:
            self.child.kill()

    def run(self, command, **kwargs):
        if self.cancelled.is_set():
            raise InterruptedError()
        if "--budget" not in command:
            self.messages.put(('stage', 'Verifying image…' if '--verify' in command
                               else 'Compiling and linking…'))
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as child:
                self.child = child
                if self.cancelled.is_set():
                    self.stop()
                out, err = child.communicate()
                if self.cancelled.is_set():
                    raise InterruptedError()
                return subprocess.CompletedProcess(command, child.returncode, out, err)
        if self.files:
            command = [command[0], '--files', *command[1:]]
        with subprocess.Popen(command, cwd=self.session.path.parent if self.files else None,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,
                              env=dict(os.environ, CVM_STUDIO_CONSOLE='1')) as child:
            self.child = child
            if self.cancelled.is_set():
                self.stop()
            self.messages.put(('running', self.interactive))
            buffers = [bytearray(), bytearray()]
            readers = [threading.Thread(target=self.stream, args=args) for args in
                       [(child.stdout, 'guest', buffers[0]), (child.stderr, 'stderr', buffers[1])]]
            for reader in readers:
                reader.start()
            writer = threading.Thread(target=self.feed, args=(child,))
            writer.start()
            child.wait()
            writer.join()
            for reader in readers:
                reader.join()
            return subprocess.CompletedProcess(command, child.returncode, *buffers)

    def feed(self, child):
        try:
            with child.stdin as pipe:
                pipe.write(self.input_data)
                pipe.flush()
                while self.interactive and child.poll() is None:
                    try:
                        line = self.lines.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if line is None:
                        break
                    pipe.write(line)
                    pipe.flush()
        except OSError:
            pass  # The program can exit without consuming all its input.

    def stream(self, pipe, key, tail):
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        while True:
            data = pipe.read1(8192)
            tail.extend(data)
            del tail[:-131072]
            text = decoder.decode(data, final=not data)
            if text:
                self.messages.put((key, text))
            if not data:
                return

    def guest_output(self, stream):
        # A multibyte character can straddle pipe reads in either runner.
        self.stream(stream, 'guest', bytearray())

    def debug(self, command):
        flags = ['--files'] if self.files else []
        with subprocess.Popen([command[0], '--studio', *flags, *command[2:]], stdin=subprocess.PIPE,
                              cwd=self.session.path.parent if self.files else None,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            self.child = child
            if self.cancelled.is_set():
                self.stop()
            reader = threading.Thread(target=self.guest_output, args=(child.stdout,))
            reader.start()
            for raw in child.stderr:
                line = decode(raw).rstrip('\r\n')
                if line.startswith('\x1e'):
                    key, _, value = line[1:].partition(' ')
                    if key == 'site':
                        pc, unit, row, path = value.split(' ', 3)
                        units = self.sites.setdefault((Path(path), int(row)), {})
                        units.setdefault(unit, pc)
                    else:
                        self.messages.put((key, value))
                else:
                    self.messages.put(('debug', line + '\n'))
            reader.join()
            return child.wait(), b''

    def work(self):
        try:
            status = self.session.execute(self.action, self.debug, self.run, self.input_data, self.arguments)
        except Exception as error:
            status = 'Action failed: ' + str(error)
        self.messages.put(('done', 'Stopped' if self.cancelled.is_set() else status))
