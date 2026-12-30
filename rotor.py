#!/usr/bin/env python3
"""Antennrotor: styr en SPID Rot1Prog från en webbläsare i hemnätet.

Körs på datorn som styrlådan är ansluten till med USB (förrådet).
Öppna sedan adressen som skrivs ut på valfri dator i samma nätverk.

    python rotor.py              starta (frågar efter port första gången)
    python rotor.py --simulera   prova utan rotor
    python rotor.py --valj-port  välj port på nytt
    python rotor.py --test       läs riktningen en gång, vrid ingenting

Protokoll (Rot1Prog, 1200 baud 8N1):
    kommando  13 byte: 'W' H1-H4 (ASCII, 360 + azimut) 00*6 K ' '
              K = 0x0F stopp, 0x1F status, 0x2F vrid
    svar       5 byte: 'W' H1 H2 H3 (råa siffror 0-9) ' '   (stopp och status)
"""
import argparse
import ipaddress
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STOP, STATUS, SET = 0x0F, 0x1F, 0x2F
FTDI = 0x0403            # USB-kretsen i SPID-lådan
SILABS = 0x10C4          # USB-kretsen i Icom-radion: ska aldrig väljas automatiskt
HERE = Path(__file__).resolve().parent
CONFIG = HERE / "rotor.json"

POLL = 1.0               # sekunder mellan lägesfrågor
GAP = 0.5                # minsta tid mellan vanliga kommandon
TOLERANCE = 2            # grader, räknas som framme
STUCK_AFTER = 8.0        # sekunder utan rörelse innan vi varnar


class RotorError(Exception):
    pass


def packet(command, azimuth=None):
    digits = b"\0\0\0\0" if azimuth is None else f"{360 + azimuth:03d}0".encode()
    return b"W" + digits + b"\0" * 6 + bytes([command]) + b" "


def parse(reply):
    """Ger läget i grader. Kan ligga utanför 0-359 när rotorn är i överlappet."""
    if len(reply) != 5 or reply[0] != 0x57 or reply[4] != 0x20 or max(reply[1:4]) > 9:
        raise RotorError("Styrlådan gav ett svar som inte går att tolka.")
    return reply[1] * 100 + reply[2] * 10 + reply[3] - 360


class Simulator:
    """Låtsas vara en Rot1Prog på serieporten. Vrider 6 grader per sekund."""

    def __init__(self, position=186.0, auto=True):
        self.pos, self.goal, self.auto = position, position, auto
        self.t, self.out = time.monotonic(), b""

    def _move(self):
        now = time.monotonic()
        step, self.t = 6.0 * (now - self.t), now
        diff = self.goal - self.pos
        self.pos += max(-step, min(step, diff))

    def write(self, data):
        self._move()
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
        raise RotorError(f"Kan inte öppna {port}. Är kabeln i, och är porten "
                         f"ledig? ({e})") from e


class Rotor(threading.Thread):
    """Äger serieporten. All trafik går genom den här tråden, stopp går alltid först."""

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
        self.error = "Ansluter till styrlådan."
        self.running = True

    # Anropas från webbservern
    def goto(self, azimuth):
        with self.lock:
            if self.error:
                raise RotorError(self.error)
            self.want_target = azimuth
        self.wake.set()

    def stop(self):
        """Begär stopp och väntar på att styrlådan har bekräftat."""
        with self.lock:
            self.want_target = None
            self.stop_done.clear()
            self.want_stop = True
        self.wake.set()
        if not self.stop_done.wait(4.0):
            raise RotorError("Styrlådan bekräftade inte stoppet. Stoppa vid lådan.")

    def status(self):
        with self.lock:
            now = time.monotonic()
            pending = self.want_target
            target = pending if pending is not None else self.target
            stuck = (self.target is not None and not self.moving
                     and now - self.moved_at > STUCK_AFTER)
            return {
                "ansluten": self.error is None,
                "fel": self.error,
                "riktning": None if self.raw is None else self.raw % 360,
                "overlapp": self.raw is not None and not 0 <= self.raw <= 360,
                "mal": target,
                "ror_sig": self.moving,
                "fast": stuck,
            }

    # Egen tråd
    def exchange(self, command, azimuth=None):
        try:
            self.link.reset_input_buffer()
            self.link.write(packet(command, azimuth))
            self.link.flush()
            if command == SET:
                return None                        # vrid-kommandot besvaras inte
            return parse(self.link.read(5))
        except (OSError, ValueError) as e:            # SerialException ärver OSError
            raise RotorError(f"Tappade kontakten med styrlådan. ({e})") from e

    def update(self, raw):
        with self.lock:
            now = time.monotonic()
            self.moving = self.raw is not None and raw != self.raw
            if self.moving:
                self.moved_at = now
            self.raw, self.read_at, self.error = raw, now, None
            if self.target is not None and not self.moving:
                diff = abs((raw - self.target + 180) % 360 - 180)
                if diff <= TOLERANCE:
                    self.target = None

    def step(self):
        if self.link is None:
            self.link = self.connect()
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
                self.want_stop = True              # glöm aldrig ett stopp, försök igen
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
                if self.link is None or misses >= 3:   # ett enstaka fel är ofarligt
                    if self.link is not None:
                        try:
                            self.link.close()
                        except OSError:
                            pass
                    with self.lock:
                        self.link, self.error = None, str(e)
                        self.moving, self.target, self.want_target = False, None, None
                    pause = 0.5 if self.want_stop else 3.0
            # Stopp får avbryta väntan, andra kommandon väntar ut GAP.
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


def make_handler(rotor, config):
    page = (HERE / "sida.html").read_text(encoding="utf-8")
    page = page.replace("__LOKATOR__", json.dumps(config.get("lokator", "")))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def local(self):
            """Bara datorer i hemnätet släpps in."""
            ip = ipaddress.ip_address(self.client_address[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                return True
            self.reply(403, {"fel": "Bara datorer i hemnätet får styra rotorn."})
            return False

        def reply(self, code, body, kind="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.local():
                return
            if self.path == "/":
                self.reply(200, page, "text/html")
            elif self.path == "/api/status":
                self.reply(200, rotor.status())
            else:
                self.reply(404, {"fel": "Sidan finns inte."})

        def do_POST(self):
            if not self.local():
                return
            # Egen rubrik krävs, så att andra webbplatser inte kan vrida antennen.
            if self.headers.get("X-Rotor") != "1":
                return self.reply(403, {"fel": "Begäran kom inte från rotorsidan."})
            try:
                size = min(int(self.headers.get("Content-Length") or 0), 1000)
                data = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/api/stopp":
                    rotor.stop()
                elif self.path == "/api/vrid":
                    az = data.get("riktning") if isinstance(data, dict) else None
                    if isinstance(az, bool) or not isinstance(az, (int, float)) or not 0 <= az <= 360:
                        return self.reply(400, {"fel": "Riktningen ska vara 0 till 360 grader."})
                    rotor.goto(round(az) % 360)
                else:
                    return self.reply(404, {"fel": "Sidan finns inte."})
                self.reply(200, rotor.status())
            except ValueError:
                self.reply(400, {"fel": "Begäran gick inte att läsa."})
            except RotorError as e:
                self.reply(503, {"fel": str(e)})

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
        sys.exit("Hittar ingen COM-port. Koppla in styrlådans USB-kabel och försök igen.")
    print("\nVilken port är styrlådan ansluten till?\n")
    for i, p in enumerate(ports, 1):
        hint = {FTDI: "  <- troligen styrlådan", SILABS: "  <- troligen radion, välj inte den"}
        print(f"  {i}. {p.device}  {p.description}{hint.get(p.vid, '')}")
    while True:
        answer = input("\nSkriv numret och tryck Enter: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(ports):
            return ports[int(answer) - 1].device


def my_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))      # skickar inget, väljer bara nätverkskort
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main():
    ap = argparse.ArgumentParser(description="Styr en SPID Rot1Prog från webbläsaren.")
    ap.add_argument("--port", help="till exempel COM5")
    ap.add_argument("--baud", type=int, help="standard 1200")
    ap.add_argument("--webbport", type=int, help="standard 8073")
    ap.add_argument("--valj-port", action="store_true")
    ap.add_argument("--simulera", action="store_true")
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()

    config = load_config()
    baud = a.baud or config.get("baud", 1200)
    web = a.webbport or config.get("webbport", 8073)
    if a.simulera:
        simulator = Simulator()
        connect = lambda: simulator
    else:
        try:
            import serial  # noqa: F401
        except ImportError:
            sys.exit("Paketet pyserial saknas. Kör: python -m pip install pyserial")
        port = a.port or (None if a.valj_port else config.get("port")) or choose_port()
        config.update(port=port, baud=baud, webbport=web)
        config.setdefault("lokator", "")
        CONFIG.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        connect = lambda: open_serial(port, baud)

    rotor = Rotor(connect)
    if a.test:
        try:
            rotor.link = connect()
            raw = rotor.exchange(STATUS)
            print(f"Kontakt. Styrlådan svarar: {raw % 360} grader. Jämför med displayen.")
        except RotorError as e:
            sys.exit(f"Ingen kontakt. {e}")
        return

    try:
        server = ThreadingHTTPServer(("0.0.0.0", web), make_handler(rotor, config))
    except OSError as e:
        sys.exit(f"Webbport {web} är upptagen. Kör programmet redan? ({e})")
    rotor.start()
    print("\nAntennrotor är igång" + (" (SIMULERING)" if a.simulera else f" på {port}") + ".")
    print(f"\n  Öppna i webbläsaren:  http://{my_ip()}:{web}\n")
    print("Låt fönstret vara öppet. Stäng det för att avsluta.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Avslutar.")
    finally:
        rotor.running = False


if __name__ == "__main__":
    main()
