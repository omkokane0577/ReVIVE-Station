"""Hardware station: talks to the ESP32-C3 RISC-V controller over USB CDC (virtual serial port).

Line protocol (one command or event per line, ASCII, '\n' terminated):

  Host -> controller                     Controller -> host
  PROFILE <json on one line>             OK PROFILE
  RUN                                    STEP <test_name>
                                         CURRENT <milliamps>
                                         RESULT <test_name> [<status>] <value>
                                         LOG <free text>
                                         DONE [<outcome>]
  ABORT                                  OK ABORT
  PING                                   PONG <firmware version>
                                         ERR <message>

The host re-evaluates every RESULT against the profile limits, so the controller's own
status/outcome fields are optional and only logged.
"""
import json
import time

from . import Station, StationError

try:
    import serial  # pyserial
except ImportError:  # pragma: no cover
    serial = None


def parse_line(line):
    """Parse one controller line into an event tuple, or None."""
    line = line.strip()
    if not line:
        return None
    head, _, rest = line.partition(" ")
    head = head.upper()
    if head == "STEP":
        return ("step", rest.strip())
    if head == "CURRENT":
        return ("current", float(rest))
    if head == "RESULT":
        parts = rest.split()
        if len(parts) == 2:
            return ("result", parts[0], parts[1])
        if len(parts) >= 3:
            return ("result", parts[0], parts[-1])
        raise ValueError(f"bad RESULT line: {line}")
    if head == "LOG":
        return ("log", rest)
    if head == "DONE":
        return ("done", rest.strip() or None)
    if head == "ERR":
        return ("error", rest)
    if head in ("OK", "PONG"):
        return ("ok", rest)
    return ("log", line)


class SerialStation(Station):
    name = "hardware"

    def __init__(self, port, baud=115200, timeout_s=60):
        if serial is None:
            raise StationError("pyserial is not installed")
        self.port, self.baud, self.timeout_s = port, int(baud), timeout_s
        self.ser = None

    def _send(self, text):
        self.ser.write((text + "\n").encode())
        self.ser.flush()

    def _readline(self):
        raw = self.ser.readline()
        return raw.decode(errors="replace") if raw else ""

    def ping(self):
        with serial.Serial(self.port, self.baud, timeout=2) as s:
            s.reset_input_buffer()
            s.write(b"PING\n")
            return s.readline().decode(errors="replace").strip()

    def abort(self):
        try:
            if self.ser:
                self._send("ABORT")
        except Exception:
            pass

    def run(self, profile, emit, should_stop):
        try:
            self.ser = serial.Serial(self.port, self.baud, timeout=0.2)
        except Exception as e:
            raise StationError(f"cannot open {self.port}: {e}")
        try:
            self.ser.reset_input_buffer()
            self._send("PROFILE " + json.dumps(profile, separators=(",", ":"), ensure_ascii=True))
            deadline = time.time() + 3
            while time.time() < deadline:
                ev = parse_line(self._readline())
                if ev and ev[0] == "ok" and ev[1].upper().startswith("PROFILE"):
                    break
                if ev and ev[0] == "error":
                    raise StationError("controller rejected profile: " + ev[1])
            else:
                raise StationError("no reply from controller (check firmware and port)")
            self._send("RUN")
            deadline = time.time() + self.timeout_s
            while time.time() < deadline:
                if should_stop():
                    self._send("ABORT")
                    return
                ev = parse_line(self._readline())
                if ev is None:
                    continue
                if ev[0] == "done":
                    emit("log", f"Controller reports DONE {ev[1] or ''}".strip())
                    return
                if ev[0] == "error":
                    raise StationError(ev[1])
                if ev[0] != "ok":
                    emit(*ev)
            self._send("ABORT")
            raise StationError("test sequence timed out")
        finally:
            try:
                self.ser.close()
            except Exception:
                pass
