#!/usr/bin/env python3
"""A pretend SPID Rot1Prog on a serial port, for trying Antennrotor without the rotor.

Runs on macOS and Linux. Start it, and start the program in another terminal:

    python simulator.py
    python rotor.py --port simulated-spid

Unlike rotor.py --simulate, the program then uses a real serial port. While it runs you can
type faults to see how the program copes. Protocol: see rotor.py.
"""
import argparse
import os
import select
import sys
import time
from pathlib import Path

try:
    import pty
    import tty
except ImportError:
    sys.exit("The simulator needs macOS or Linux. On Windows, use: rotor.py --simulate")

from rotor import SET, STOP, Simulator

LINK = Path(__file__).resolve().parent / "simulated-spid"
HELP = """Type a word (or its first letter) and press Enter:
  ok        reply correctly again
  silence   receive but never reply, as if the box is off
  garbage   reply with random bytes, as with the wrong speed or a bad cable
  wrong     reply as a Rot2Prog, and don't turn, as with the wrong protocol in the box
  unplug    pull out the USB cable (the rotor keeps turning)
  plug      put it back
  manual    box not in Auto: replies, but doesn't turn
  auto      box in Auto again
  quit
"""


class Box:
    """The control box and its cable. `port` is what the program should open."""

    def __init__(self, link=None, **kw):
        self.sim = Simulator(**kw)
        self.fault = "ok"
        self.log = []                              # (time, command) for everything received
        self.on_command = lambda command, packet: None
        self.link = link and Path(link)
        self.plugged = True                        # set to False to pull out the cable
        self._open()

    def _open(self):
        self.data = b""
        self.master, self.slave = pty.openpty()
        tty.setraw(self.master)
        tty.setraw(self.slave)
        self.port = self.tty = os.ttyname(self.slave)
        if self.link:
            if self.link.is_symlink():             # left behind by an earlier run
                self.link.unlink()
            self.link.symlink_to(self.tty)
            self.port = str(self.link)

    def _close(self):
        if self.link and self.link.is_symlink() and os.readlink(self.link) == self.tty:
            self.link.unlink()
        os.close(self.master)
        os.close(self.slave)
        self.master = None

    def serve(self, timeout):
        """Waits at most `timeout` seconds for commands and answers them."""
        if self.plugged and self.master is None:
            self._open()
        elif not self.plugged and self.master is not None:
            self._close()
        if self.master is None:
            time.sleep(timeout)
            return
        if not select.select([self.master], [], [], timeout)[0]:
            return
        self.data += os.read(self.master, 64)
        while len(self.data) >= 13:
            packet, self.data = self.data[:13], self.data[13:]
            self.log.append((time.monotonic(), packet[11]))
            self.on_command(packet[11], packet)
            reply = self.answer(packet)
            if reply:
                time.sleep(.15)                    # about as long as the real box takes
                os.write(self.master, reply)

    def answer(self, packet):
        if self.fault == "silence":
            return b""
        if self.fault == "wrong" and packet[11] == SET:
            return b""
        self.sim.write(packet)
        reply = self.sim.read(5)
        if self.fault == "garbage" and reply:
            return os.urandom(8)
        if self.fault == "wrong" and reply:        # Rot2Prog: tenths, elevation 0 and resolution
            return reply[:4] + bytes([0, 2, 3, 6, 0, 0, 2]) + b" "
        return reply


def main():
    ap = argparse.ArgumentParser(description="A pretend SPID Rot1Prog on a serial port.")
    ap.add_argument("--link", type=Path, default=LINK, help="name of the port, default %(default)s")
    ap.add_argument("--position", type=float, default=186.0, help="heading at start, -180 to 540")
    a = ap.parse_args()
    if a.link.exists() and not a.link.is_symlink():
        sys.exit(f"{a.link} already exists and is not a simulated port.")

    box = Box(a.link, position=a.position)
    shown = None

    def show(command, packet):
        if command == SET:
            say(f"Turn to {int(packet[1:4]) - 360}")
        elif command == STOP:
            say("Stop")

    def say(text):
        print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)

    box.on_command = show
    print(f"The simulated control box is running. In another terminal, start:\n\n"
          f"  python3 rotor.py --port {a.link}\n\n{HELP}", flush=True)
    typing, typed = True, b""
    try:
        while True:
            box.serve(.05)
            box.sim.move()
            position = round(box.sim.pos)
            if position != shown:
                if shown is None or position % 5 == 0 or box.sim.pos == box.sim.goal:
                    say(f"Display {position}")
                shown = position
            if typing and select.select([sys.stdin], [], [], 0)[0]:
                new = os.read(sys.stdin.fileno(), 1000)     # readline would hide a second line
                typing = bool(new)                 # keep running if there is no keyboard
                typed += new
            if b"\n" not in typed:
                continue
            line, typed = typed.split(b"\n", 1)
            word = line.decode(errors="replace").strip().lower()
            choice = next((w for w in ("ok", "silence", "garbage", "wrong", "unplug", "plug",
                                       "manual", "auto", "quit") if word in (w, w[0])), None)
            if choice == "quit":
                break
            elif choice == "unplug":
                box.plugged = False
                say("Unplugged")
            elif choice == "plug":
                box.plugged = True
                say("Plugged in")
            elif choice in ("manual", "auto"):
                box.sim.auto = choice == "auto"
                say("Auto" if box.sim.auto else "Manual: turn commands are ignored")
            elif choice:
                box.fault = choice
                say(f"Replies: {choice}")
            elif word:
                print(f"Don't know {word!r}.\n{HELP}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        box.plugged = False
        box.serve(0)                               # removes the port


if __name__ == "__main__":
    main()
