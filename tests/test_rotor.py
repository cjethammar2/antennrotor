"""Runs the program against a simulated control box on a pseudoterminal (Linux and macOS).

    python tests/test_rotor.py            all tests, each in its own process, at the same time
    python tests/test_rotor.py test_stop  only the tests named
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rotor as R
import simulator


class Box(simulator.Box):
    """The simulator program's control box, run by a thread. Real pyserial talks to it."""

    def __init__(self, link=None, **kw):
        super().__init__(link, **kw)
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            self.serve(.05)


def start(box, log=None):
    rotor = R.Rotor(lambda: R.open_serial(box.port, 1200))
    rotor.start()
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(rotor, {"locator": "JO67"}, log))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    wait(lambda: status(url)["connected"])
    return url


def call(url, path, body=None, headers={"X-Rotor": "1"}):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url + path, data=data, headers=headers if body is not None else {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def status(url):
    return call(url, "/api/status")[1]


def wait(ready, timeout=8):
    end = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < end, "timed out"
        time.sleep(.05)


def test_packets():
    assert R.packet(R.SET, 123).hex(" ") == "57 34 38 33 30 00 00 00 00 00 00 2f 20"
    assert R.packet(R.STATUS).hex(" ") == "57 00 00 00 00 00 00 00 00 00 00 1f 20"
    assert R.parse(bytes.fromhex("5703070220")) == 12
    for bad in (b"", b"W\x03\x07\x02", b"X\x03\x07\x02 ", b"W\x30\x37\x32 "):
        try:
            R.parse(bad)
        except R.RotorError:
            continue
        raise AssertionError(bad)


def test_bad_requests():
    box = Box()
    url = start(box)
    assert status(url)["heading"] == 186
    for body in ({"heading": 361}, {"heading": -1}, {"heading": "90"}, {"heading": True}, {}, [1],
                 {"heading": float("nan")}, b"junk"):
        assert call(url, "/api/turn", body)[0] == 400, body
    assert call(url, "/api/turn", {"heading": 90}, {})[0] == 403
    assert box.sim.goal == 186


def test_other_host_names_are_refused():
    """A website can point its own name at this computer (DNS rebinding). The browser then
    lets it read the answers and send our header, but the Host header gives it away."""
    box = Box()
    url = start(box, new_log())
    evil = {"Host": "evil.example:8073", "X-Rotor": "1"}
    assert call(url, "/api/turn", {"heading": 90}, evil)[0] == 403
    for path in ("/", "/api/status", "/api/log"):
        try:
            urllib.request.urlopen(urllib.request.Request(url + path, headers=evil))
        except urllib.error.HTTPError as e:
            assert e.code == 403, (path, e.code)
        else:
            raise AssertionError(path)
    name = socket.gethostname()
    for host in ("192.168.0.20:8073", "localhost", "[::1]:8073", name.upper() + ":8073",
                 name.split(".")[0] + ".local"):
        assert call(url, "/api/stop", {}, {"Host": host, "X-Rotor": "1"})[0] == 200, host
    assert box.sim.goal == 186


def test_bad_content_length():
    url = start(Box())
    for size in ("-1", "1001", "junk"):
        with socket.create_connection(("127.0.0.1", int(url.rsplit(":")[-1])), timeout=3) as s:
            s.sendall(f"POST /api/turn HTTP/1.0\r\nHost: localhost\r\nX-Rotor: 1\r\n"
                      f"Content-Length: {size}\r\n\r\n".encode())
            assert b" 400 " in s.recv(100), size     # at once, without waiting for a body


def test_turn():
    url = start(Box())
    assert call(url, "/api/turn", {"heading": 200})[0] == 200
    time.sleep(1.8)
    s = status(url)
    assert s["moving"] and s["target"] == 200, s
    time.sleep(4)
    s = status(url)
    assert s["heading"] == 200 and s["target"] is None and not s["moving"], s


def test_stop():
    box = Box()
    url = start(box)
    call(url, "/api/turn", {"heading": 20})
    time.sleep(3)
    t = time.monotonic()
    assert call(url, "/api/stop", {})[0] == 200
    print(f"stop answered in {time.monotonic() - t:.2f} s")
    pos = box.sim.pos
    time.sleep(2)
    assert abs(box.sim.pos - pos) < .1 and pos > 150


def test_lost_contact():
    """Loses contact and recovers. A stop during the break must not be forgotten."""
    box = Box()
    url = start(box)
    call(url, "/api/turn", {"heading": 20})
    wait(lambda: status(url)["moving"])
    box.fault = "silence"
    wait(lambda: not status(url)["connected"], 10)
    assert call(url, "/api/turn", {"heading": 20})[0] == 503
    code, answer = call(url, "/api/stop", {})
    assert code == 503
    print("during the break:", answer)
    n = len(box.log)
    time.sleep(2)
    print("tries per second during the break:", (len(box.log) - n) / 2)
    box.fault = "ok"
    wait(lambda: status(url)["connected"])
    assert any(k == R.STOP for _, k in box.log[n:]) and box.sim.goal == box.sim.pos


def test_overlap_and_box_not_in_auto():
    url = start(Box(position=-20., auto=False))
    s = status(url)
    assert s["heading"] == 340 and s["overlap"], s
    call(url, "/api/turn", {"heading": 90})
    time.sleep(10.5)
    assert status(url)["stuck"]


def test_missing_port():
    rotor = R.Rotor(lambda: R.open_serial("/dev/doesnotexist", 1200))
    rotor.start()
    wait(lambda: "doesnotexist" in rotor.status()["error"])


def new_log(**kw):
    return R.start_log(Path(tempfile.mkdtemp()) / "log.txt", **kw)


def text(log):
    return log.read().decode()


def test_log_shows_bytes_both_ways():
    log = new_log()
    start(Box(), log)
    assert "57 00 00 00 00 00 00 00 00 00 00 1f 20" in text(log), text(log)
    assert "57 05 04 06 20" in text(log) and "186" in text(log), text(log)


def test_log_tells_silence_from_wrong_protocol():
    """A Rot2Prog replies with 12 bytes. All of them must end up in the log."""
    log = new_log()
    box = Box()
    url = start(box, log)
    box.fault = "silence"
    wait(lambda: not status(url)["connected"])
    assert "did not reply" in status(url)["error"], status(url)
    box.fault = "wrong"
    wait(lambda: "understood" in (status(url)["error"] or ""), 15)
    assert "got 57 05 04 06 00 then 02 03 06 00 00 02 20" in text(log), text(log)


def test_log_folds_idle_polling():
    log = new_log()
    start(Box(), log)
    time.sleep(4)
    assert text(log).count("57 05 04 06 20") <= 2, text(log)     # before and after "Contact"
    assert "repeated" in text(log).splitlines()[-1], text(log)


def test_log_commands():
    log = new_log()
    url = start(Box(), log)
    call(url, "/api/turn", {"heading": 200})
    wait(lambda: "2f 20" in text(log))             # a stop right away would cancel it unsent
    call(url, "/api/turn", {"heading": 999})
    call(url, "/api/stop", {})
    lines = [line for line in text(log).splitlines() if "127.0.0.1" in line]
    assert [w in line for w, line in zip(("200", "999", "stop"), lines)] == [True] * 3, lines
    assert "400" in lines[1], lines
    assert "0f 20" in text(log), text(log)


def test_log_download():
    log = new_log()
    url = start(Box(), log)
    with urllib.request.urlopen(url + "/api/log") as r:
        assert "attachment" in r.headers["Content-Disposition"], r.headers
        assert b"57 05 04 06 20" in r.read()
    assert call(start(Box()), "/api/log")[0] == 404


def test_log_keeps_size_down_even_if_the_file_is_locked():
    log = new_log(size=2000)
    for i in range(100):
        R.log.info("line %d", i)
    lines = text(log).splitlines()
    assert "line 99" in lines[-1] and len(text(log)) < 4500, len(text(log))
    numbers = [int(line.split()[-1]) for line in lines]
    assert numbers == sorted(numbers) and len(numbers) > 20
    log.rotator = lambda *a: (_ for _ in ()).throw(PermissionError("in use"))   # as on Windows
    for i in range(100, 200):
        R.log.info("line %d", i)
    assert all(f"line {i}" in text(log) for i in range(100, 200))


def test_log_crash_in_rotor_thread():
    log = new_log()
    R.Rotor(lambda: 1 / 0).start()
    wait(lambda: "ZeroDivisionError" in text(log))


def test_log_from_connection_test():
    """The whole program, in a folder of its own so that no real settings are touched."""
    folder = Path(tempfile.mkdtemp())
    for name in ("rotor.py", "page.html"):
        shutil.copy(ROOT / name, folder)
    run = subprocess.run([sys.executable, "rotor.py", "--test", "--port", "/dev/doesnotexist"],
                         cwd=folder, capture_output=True, text=True)
    assert run.returncode and R.LOG.name in run.stderr, run
    log = (folder / R.LOG.name).read_text()
    code = subprocess.run(["git", "hash-object", "rotor.py"], cwd=folder,
                          capture_output=True, text=True).stdout.strip()
    for word in ("--test", "Python", "pyserial", "Ports", code[:10], "doesnotexist"):
        assert word in log, (word, log)


def test_box_wrong_protocol_does_not_turn():
    box = Box()
    url = start(box)
    box.fault = "wrong"
    call(url, "/api/turn", {"heading": 90})
    time.sleep(1.5)
    assert box.sim.goal == 186


def test_box_unplugged_while_turning():
    """Like a real cable: the port disappears, and comes back under the same name."""
    log = new_log()
    link = Path(tempfile.mkdtemp()) / "spid"
    box = Box(link)
    url = start(box, log)
    call(url, "/api/turn", {"heading": 90})
    wait(lambda: status(url)["moving"])
    box.plugged = False
    wait(lambda: not status(url)["connected"])
    wait(lambda: "Can't open" in text(log))
    pos = status(url)["heading"]
    time.sleep(1)
    box.plugged = True
    wait(lambda: status(url)["connected"])
    assert status(url)["heading"] < pos, "the rotor should have kept turning meanwhile"
    assert "crashed" not in text(log), text(log)


def run_simulator():
    """Starts the simulator program and a rotor on its port. Returns the parts and order(word)."""
    link = Path(tempfile.mkdtemp()) / "spid"
    sim = subprocess.Popen([sys.executable, ROOT / "simulator.py", "--link", link], text=True,
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def order(words):
        sim.stdin.write(words + "\n")
        sim.stdin.flush()

    wait(link.is_symlink)
    rotor = R.Rotor(lambda: R.open_serial(str(link), 1200))
    rotor.start()
    wait(lambda: rotor.status()["connected"])
    return sim, link, rotor, order


def check_fault(word, problem, cure="ok"):
    sim, link, rotor, order = run_simulator()
    order(word)
    wait(lambda: not rotor.status()["connected"], 10)
    assert problem in rotor.status()["error"], rotor.status()
    order(cure)
    wait(lambda: rotor.status()["connected"], 10)
    order("quit")
    assert sim.wait(5) == 0


def test_simulator_silence():
    check_fault("silence", "did not reply")


def test_simulator_garbage():
    check_fault("garbage", "understood")


def test_simulator_wrong_protocol():
    check_fault("wrong", "understood")


def test_simulator_unplug():
    check_fault("unplug", "", "plug")


def test_simulator_quick_unplug_and_plug():
    sim, link, rotor, order = run_simulator()
    order("unplug\nplug")
    time.sleep(1)
    assert link.is_symlink()
    order("quit")


def test_simulator_shows_commands_and_cleans_up():
    sim, link, rotor, order = run_simulator()
    rotor.goto(200)
    wait(lambda: rotor.status()["moving"])
    rotor.stop()
    order("manual\nnonsense\nquit")
    out = sim.communicate(timeout=5)[0]
    assert sim.returncode == 0 and not link.is_symlink(), out
    for words in (f"--port {link}", "Turn to 200", "Stop", "Manual", "nonsense"):
        assert words in out, (words, out)


def test_simulator_does_not_replace_a_file():
    link = Path(tempfile.mkdtemp()) / "spid"
    link.write_text("mine")
    run = subprocess.run([sys.executable, ROOT / "simulator.py", "--link", link],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=5)
    assert run.returncode and "already" in run.stderr, run
    assert link.read_text() == "mine"


if __name__ == "__main__":
    tests = {name: f for name, f in globals().items() if name.startswith("test_")}
    if len(sys.argv) == 2:
        tests[sys.argv[1]]()
        sys.exit()
    jobs = {name: subprocess.Popen([sys.executable, __file__, name], text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            for name in sys.argv[1:] or tests}
    failed = []
    for name, job in jobs.items():
        output = job.communicate()[0]
        print("ok  " if job.returncode == 0 else "FAIL", name)
        if output:
            print("     " + output.rstrip().replace("\n", "\n     "))
        if job.returncode:
            failed.append(name)
    sys.exit(f"{len(failed)} failed: {', '.join(failed)}" if failed else 0)
