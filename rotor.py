#!/usr/bin/env python3
"""Antennrotor: control a SPID Rot1Prog from a web browser on the home network.

Runs on the computer the control box is connected to by USB (the storage room).
Then open the address it prints on any computer on the same network.

    python rotor.py                start (asks for the port the first time)
    python rotor.py --simulate     try it without a rotor
    python rotor.py --choose-port  choose the port again
    python rotor.py --test         read the heading once, turn nothing

Protocol (Rot1Prog, 1200 baud 8N1):
    command  13 bytes: 'W' H1-H4 (ASCII, 360 + azimuth) 00*6 K ' '
             K = 0x0F stop, 0x1F status, 0x2F turn
    reply     5 bytes: 'W' H1 H2 H3 (raw digits 0-9) ' '   (stop and status)

Everything sent to and received from the control box is written to antennrotor-log.txt.
"""
import argparse
import hashlib
import ipaddress
import json
import logging
import logging.handlers
import platform
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STOP, STATUS, SET = 0x0F, 0x1F, 0x2F
FTDI = 0x0403            # the USB chip in the SPID box
SILABS = 0x10C4          # the USB chip in the Icom radio: never choose it automatically
HERE = Path(__file__).resolve().parent
CONFIG = HERE / "rotor.json"
LOG = HERE / "antennrotor-log.txt"

POLL = 1.0               # seconds between position queries
GAP = 0.5                # shortest time between ordinary commands
TOLERANCE = 2            # degrees, counts as arrived
STUCK_AFTER = 8.0        # seconds without movement before we warn


log = logging.getLogger("antennrotor")
log.addHandler(logging.NullHandler())
log.propagate = False


class RotorError(Exception):
    pass


class LogFile(logging.handlers.RotatingFileHandler):
    """The debug log. At most two files of `size` bytes. A line that comes again within a
    minute is only counted, so that idle polling doesn't push out what matters."""

    def __init__(self, path, size):
        super().__init__(path, maxBytes=size, backupCount=1, encoding="utf-8")
        self.setFormatter(logging.Formatter(
            "%(before)s%(asctime)s.%(msecs)03d %(levelname)-7s %(message)s%(took)s",
            "%Y-%m-%d %H:%M:%S"))
        self.last, self.since, self.count = None, 0.0, 0

    def repeated(self):
        return f"    [line above repeated {self.count} more times]\n" if self.count else ""

    def emit(self, record):
        message, now = record.getMessage(), time.monotonic()
        if message == self.last and not record.exc_info and now - self.since < 60:
            self.count += 1
            return
        record.before, record.took = self.repeated(), getattr(record, "took", "")
        self.last, self.since, self.count = message, now, 0
        super().emit(record)

    def rotate(self, source, dest):
        try:
            super().rotate(source, dest)
        except OSError:                            # Windows: open in another program
            pass                                   # keep writing to the same file

    def read(self):
        with self.lock:
            self.flush()
            files = [Path(self.baseFilename + end) for end in (".1", "")]
            return b"".join(f.read_bytes() for f in files if f.exists()) + self.repeated().encode()


def start_log(path, size=2_000_000):
    """Returns the log file, or None if it can't be written. The rotor must work anyway."""
    try:
        handler = LogFile(path, size)
    except OSError as e:
        print(f"Can't write the debug log {path}. ({e})")
        return None
    log.addHandler(handler)
    log.setLevel(logging.DEBUG)

    def crash(kind, error, trace):
        log.critical("The program crashed", exc_info=(kind, error, trace))
        sys.__excepthook__(kind, error, trace)
    sys.excepthook = crash
    threading.excepthook = lambda a: crash(a.exc_type, a.exc_value, a.exc_traceback)
    return handler


def code_id():
    """The hash git gives this file: git log --find-object=<hash> shows which version it is."""
    code = Path(__file__).read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(code) + code).hexdigest()[:10]


def describe_ports():
    try:
        from serial.tools import list_ports
        return "; ".join(f"{p.device} {p.description} [{p.hwid}]"
                         for p in list_ports.comports()) or "none"
    except Exception as e:                         # only for the log, must never stop anything
        return f"could not be listed ({e!r})"


def fail(message):
    log.error(message)
    sys.exit(message)


def packet(command, azimuth=None):
    digits = b"\0\0\0\0" if azimuth is None else f"{360 + azimuth:03d}0".encode()
    return b"W" + digits + b"\0" * 6 + bytes([command]) + b" "


def parse(reply):
    """Returns the position in degrees. Can be outside 0-359 when the rotor is in the overlap."""
    if not reply:
        raise RotorError("The control box did not reply.")
    if len(reply) != 5 or reply[0] != 0x57 or reply[4] != 0x20 or max(reply[1:4]) > 9:
        raise RotorError("The control box sent a reply that could not be understood.")
    return reply[1] * 100 + reply[2] * 10 + reply[3] - 360


class Simulator:
    """Pretends to be a Rot1Prog on the serial port. Turns 6 degrees per second."""

    def __init__(self, position=186.0, auto=True):
        self.pos, self.goal, self.auto = position, position, auto
        self.t, self.out = time.monotonic(), b""

    def move(self):
        now = time.monotonic()
        step, self.t = 6.0 * (now - self.t), now
        diff = self.goal - self.pos
        self.pos += max(-step, min(step, diff))

    def write(self, data):
        self.move()
        if len(data) != 13 or data[0] != 0x57 or data[12] != 0x20:
            return
        if data[11] == SET and self.auto:
            self.goal = float(int(data[1:4]) - 360)
        if data[11] == STOP:
            self.goal = self.pos
        if data[11] in (STOP, STATUS):
            value = round(self.pos) + 360
            self.out = b"W" + bytes(int(c) for c in f"{value:03d}") + b" "

    def read(self, n):
        chunk, self.out = self.out[:n], self.out[n:]
        return chunk

    @property
    def in_waiting(self):
        return len(self.out)

    def reset_input_buffer(self):
        self.out = b""

    def flush(self):
        pass

    def close(self):
        pass


def open_serial(port, baud):
    import serial
    try:
        return serial.Serial(port, baud, bytesize=8, parity="N", stopbits=1,
                             timeout=1.0, write_timeout=1.0)
    except (serial.SerialException, OSError, ValueError) as e:
        raise RotorError(f"Can't open {port}. Is the cable plugged in, and is the "
                         f"port free? ({e})") from e


class Rotor(threading.Thread):
    """Owns the serial port. All traffic goes through this thread, and stop always goes first."""

    def __init__(self, connect):
        super().__init__(daemon=True)
        self.connect = connect
        self.link = None
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.want_stop = False
        self.want_target = None
        self.stop_done = threading.Event()
        self.raw = None
        self.read_at = None
        self.target = None
        self.moving = False
        self.moved_at = 0.0
        self.error = "Connecting to the control box."
        self.port_open = False                     # these two only avoid repetition in the log
        self.said_stuck = False
        self.running = True

    # Called from the web server
    def goto(self, azimuth):
        with self.lock:
            if self.error:
                raise RotorError(self.error)
            self.want_target = azimuth
        self.wake.set()

    def stop(self):
        """Requests a stop and waits for the control box to confirm it."""
        with self.lock:
            self.want_target = None
            self.stop_done.clear()
            self.want_stop = True
        self.wake.set()
        if not self.stop_done.wait(4.0):
            raise RotorError("The control box did not confirm the stop. Stop it at the box.")

    def stuck(self):
        return (self.target is not None and not self.moving
                and time.monotonic() - self.moved_at > STUCK_AFTER)

    def status(self):
        with self.lock:
            pending = self.want_target
            target = pending if pending is not None else self.target
            return {
                "connected": self.error is None,
                "error": self.error,
                "heading": None if self.raw is None else self.raw % 360,
                "overlap": self.raw is not None and not 0 <= self.raw <= 360,
                "target": target,
                "moving": self.moving,
                "stuck": self.stuck(),
            }

    # Own thread
    def exchange(self, command, azimuth=None):
        sent, start = packet(command, azimuth), time.monotonic()
        note = {STOP: "STOP  ", STATUS: "STATUS", SET: "TURN  "}[command] + f" sent {sent.hex(' ')}"
        try:
            # Bytes nobody asked for: a late reply, or a reply to a turn command.
            extra = self.link.read(self.link.in_waiting) if self.link.in_waiting else b""
            if extra:
                note = f"(unread since last time: {extra[:64].hex(' ')}) {note}"
            self.link.reset_input_buffer()
            self.link.write(sent)
            self.link.flush()
            if command == SET:
                return None                        # the turn command gets no reply
            reply = self.link.read(5)
            note += f" got {reply.hex(' ') or 'nothing'}"
            try:
                raw = parse(reply)
            except RotorError:
                if reply:                          # get the rest before the port is closed
                    time.sleep(0.1)
                    note += f" then {self.link.read(self.link.in_waiting)[:64].hex(' ') or 'nothing'}"
                raise
            note += f" = {raw} degrees"
            return raw
        except (OSError, ValueError) as e:            # SerialException inherits OSError
            note += f" failed: {e!r}"
            raise RotorError(f"Lost contact with the control box. ({e})") from e
        finally:
            log.debug(note, extra={"took": f" ({(time.monotonic() - start) * 1000:.0f} ms)"})

    def update(self, raw):
        with self.lock:
            now = time.monotonic()
            if self.error is not None:
                log.info("Contact with the control box")
            self.moving = self.raw is not None and raw != self.raw
            if self.moving:
                self.moved_at = now
            self.raw, self.read_at, self.error = raw, now, None
            if self.target is not None and not self.moving:
                diff = abs((raw - self.target + 180) % 360 - 180)
                if diff <= TOLERANCE:
                    log.info("Arrived at %d degrees", self.target)
                    self.target = None
            if self.stuck() and not self.said_stuck:
                log.warning("The rotor is not moving towards %d degrees. Not in Auto mode?", self.target)
            self.said_stuck = self.stuck()

    def step(self):
        if self.link is None:
            try:
                self.link = self.connect()
            except RotorError as e:
                self.port_open = False
                log.warning("%s Ports now: %s", e, describe_ports())
                raise
            if not self.port_open:
                log.info("Port opened")
                self.port_open = True
        with self.lock:
            stop, self.want_stop = self.want_stop, False
            target = None if stop else self.want_target
            if target is not None:
                self.want_target = None
                self.target, self.moved_at = target, time.monotonic()
        if stop:
            try:
                raw = self.exchange(STOP)
            except RotorError:
                self.want_stop = True              # never forget a stop, try again
                raise
            with self.lock:
                self.target = None
            self.update(raw)
            self.stop_done.set()
        elif target is not None:
            self.exchange(SET, target)
        else:
            self.update(self.exchange(STATUS))

    def run(self):
        misses = 0
        while self.running:
            try:
                self.step()
                misses = 0
                pause = GAP
            except RotorError as e:
                misses += 1
                pause = 0.05 if self.want_stop else GAP
                if self.link is None or misses >= 3:   # a single error is harmless
                    if self.link is not None:
                        try:
                            self.link.close()
                        except OSError:
                            pass
                    if str(e) != self.error:
                        log.warning("No contact: %s", e)
                    with self.lock:
                        self.link, self.error = None, str(e)
                        self.moving, self.target, self.want_target = False, None, None
                    pause = 0.5 if self.want_stop else 3.0
            # A stop may cut the wait short, other commands wait out GAP.
            end = time.monotonic() + pause
            poll_end = end + max(0.0, POLL - pause)
            while self.running and time.monotonic() < poll_end:
                if self.want_stop and (self.link is not None and not misses
                                       or time.monotonic() >= end):
                    break
                if self.want_target is not None and time.monotonic() >= end:
                    break
                self.wake.wait(0.05)
                self.wake.clear()


def is_our_address(host):
    """True for an IP address or this computer's own name. Any other name in the Host header
    means that a website has pointed its name at us to get past the browser's protection."""
    name = host.strip().lower()
    name = name[1:].split("]")[0] if name.startswith("[") else name.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        own = socket.gethostname().lower()
        return name in ("localhost", own, own.split(".")[0], own.split(".")[0] + ".local")


def make_handler(rotor, config, logfile=None):
    page = (HERE / "page.html").read_text(encoding="utf-8")
    page = page.replace("__LOCATOR__", json.dumps(config.get("locator", "")))

    class Handler(BaseHTTPRequestHandler):
        body = b""
        timeout = 10                               # seconds a silent connection is kept

        def log_message(self, *args):
            pass

        def local(self):
            """Only computers on the home network are let in, and only by our own address."""
            if not is_our_address(self.headers.get("Host") or ""):
                self.reply(403, {"error": "Use the address shown in the program's window."})
                return False
            ip = ipaddress.ip_address(self.client_address[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                return True
            self.reply(403, {"error": "Only computers on the home network may control the rotor."})
            return False

        def reply(self, code, body, kind="application/json", filename=None):
            if self.command == "POST" or code >= 400:
                log.info("%s asked for %r %r, answer %d %s", self.client_address[0], self.path,
                         self.body, code, body.get("error") or "")
            data = (body if isinstance(body, bytes) else body.encode() if isinstance(body, str)
                    else json.dumps(body).encode())
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.local():
                return
            if self.path == "/":
                log.info("%s opened the page (%s)", self.client_address[0],
                         self.headers.get("User-Agent"))
                self.reply(200, page, "text/html")
            elif self.path == "/api/status":
                self.reply(200, rotor.status())
            elif self.path == "/api/log" and logfile:
                self.reply(200, logfile.read(), "text/plain",
                           time.strftime("antennrotor-log-%Y-%m-%d-%H%M.txt"))
            else:
                self.reply(404, {"error": "No such page."})

        def do_POST(self):
            if not self.local():
                return
            # A custom header is required so that other websites can't turn the antenna.
            if self.headers.get("X-Rotor") != "1":
                return self.reply(403, {"error": "The request did not come from the rotor page."})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 <= size <= 1000:
                    raise ValueError("bad length")
                self.body = self.rfile.read(size)
                data = json.loads(self.body or b"{}")
                if self.path == "/api/stop":
                    rotor.stop()
                elif self.path == "/api/turn":
                    az = data.get("heading") if isinstance(data, dict) else None
                    if isinstance(az, bool) or not isinstance(az, (int, float)) or not 0 <= az <= 360:
                        return self.reply(400, {"error": "The heading must be 0 to 360 degrees."})
                    rotor.goto(round(az) % 360)
                else:
                    return self.reply(404, {"error": "No such page."})
                self.reply(200, rotor.status())
            except ValueError:
                self.reply(400, {"error": "The request could not be read."})
            except RotorError as e:
                self.reply(503, {"error": str(e)})

    return Handler


def load_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def choose_port():
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    if not ports:
        fail("No COM port found. Plug in the control box's USB cable and try again.")
    print("\nWhich port is the control box connected to?\n")
    for i, p in enumerate(ports, 1):
        hint = {FTDI: "  <- probably the control box", SILABS: "  <- probably the radio, don't choose it"}
        print(f"  {i}. {p.device}  {p.description}{hint.get(p.vid, '')}")
    while True:
        answer = input("\nType the number and press Enter: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(ports):
            return ports[int(answer) - 1].device


def my_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))      # sends nothing, only picks the network card
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main():
    ap = argparse.ArgumentParser(description="Control a SPID Rot1Prog from the browser.")
    ap.add_argument("--port", help="for example COM5")
    ap.add_argument("--baud", type=int, help="default 1200")
    ap.add_argument("--webport", type=int, help="default 8073")
    ap.add_argument("--choose-port", action="store_true")
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()

    logfile = start_log(LOG)
    config = load_config()
    log.info("Started: rotor.py %s", " ".join(sys.argv[1:]))
    log.info("Code %s, Python %s, %s, time zone %s", code_id(), platform.python_version(),
             platform.platform(), time.strftime("%z"))
    log.info("Settings: %s", config)
    baud = a.baud or config.get("baud", 1200)
    web = a.webport or config.get("webport", 8073)
    if a.simulate:
        simulator = Simulator()
        connect = lambda: simulator
    else:
        try:
            import serial
        except ImportError:
            fail("The pyserial package is missing. Run: python -m pip install pyserial")
        log.info("pyserial %s. Ports: %s", serial.__version__, describe_ports())
        port = a.port or (None if a.choose_port else config.get("port")) or choose_port()
        config.update(port=port, baud=baud, webport=web)
        config.setdefault("locator", "")
        CONFIG.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        connect = lambda: open_serial(port, baud)

    log.info("Using %s at %d baud", "the simulator" if a.simulate else port, baud)
    rotor = Rotor(connect)
    if a.test:
        try:
            rotor.link = connect()
            raw = rotor.exchange(STATUS)
            print(f"Contact. The control box says {raw % 360} degrees. Compare with its display.")
        except RotorError as e:
            fail(f"No contact. {e}\nDetails are in {LOG.name}, in the same folder as this program.")
        return

    try:
        server = ThreadingHTTPServer(("0.0.0.0", web), make_handler(rotor, config, logfile))
    except OSError as e:
        fail(f"Web port {web} is in use. Is the program already running? ({e})")
    server.handle_error = lambda request, address: log.info(
        "The connection to %s broke", address[0], exc_info=True)
    rotor.start()
    print("\nAntennrotor is running" + (" (SIMULATION)" if a.simulate else f" on {port}") + ".")
    log.info("Web page at http://%s:%d", my_ip(), web)
    print(f"\n  Open in the browser:  http://{my_ip()}:{web}\n")
    print("Leave this window open. Close it to quit.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Quitting.")
    finally:
        rotor.running = False
        log.info("Stopped")


if __name__ == "__main__":
    main()
