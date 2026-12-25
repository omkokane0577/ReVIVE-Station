"""Simulated test station: behaves like the ESP32-C3 + FPGA hardware so the software can be demonstrated
and tested before the hardware exists. Each scenario models a real fault class."""
import random
import time

from . import Station

SCENARIOS = {
    "random": "Random mix (realistic)",
    "good": "Good chip",
    "short": "Supply short / over-current",
    "no_swd": "No SWD response (dead core or read-out issue)",
    "remarked": "Remarked part (device ID mismatch)",
    "dead_gpio": "Damaged GPIO pins",
    "uart_fail": "USART1 damaged",
    "i2c_nack": "I²C1 no acknowledge",
}

STEP_TIME = {  # seconds at speed 1.0, roughly matching the expected hardware timing
    "supply_current": 1.2, "swd_device_id": 1.0, "flash_size": 0.5, "firmware_load": 2.0,
    "gpio_readback": 1.6, "usart1_loopback": 1.0, "spi1_transfer": 0.8, "i2c1_ack": 0.8,
}


class SimulatedStation(Station):
    name = "simulator"

    def __init__(self, scenario="random", speed=1.0, seed=None):
        self.rng = random.Random(seed)
        if scenario == "random":
            scenario = self.rng.choices(
                ["good", "short", "no_swd", "remarked", "dead_gpio", "uart_fail", "i2c_nack"],
                weights=[62, 6, 8, 6, 9, 5, 4])[0]
        self.scenario = scenario
        self.speed = max(0.05, float(speed))
        self._abort = False

    def abort(self):
        self._abort = True

    def _wait(self, t, should_stop):
        end = time.time() + t / self.speed
        while time.time() < end:
            if self._abort or should_stop():
                return False
            time.sleep(0.02)
        return True

    def value(self, name):
        s, r = self.scenario, self.rng
        if name == "supply_current":
            return f"{(r.uniform(92, 99) if s == 'short' else r.gauss(18.5, 0.25)):.1f}"
        if name == "swd_device_id":
            return "ERROR" if s == "no_swd" else ("0x414" if s == "remarked" else "0x410")
        if name == "flash_size":
            return "64"
        if name == "firmware_load":
            return "OK"
        if name == "gpio_readback":
            return str(16 - r.choice([1, 2, 3])) if s == "dead_gpio" else "16"
        if name == "usart1_loopback":
            return str(r.randint(9, 64)) if s == "uart_fail" else "0"
        if name == "spi1_transfer":
            return "0"
        if name == "i2c1_ack":
            return "NACK" if s == "i2c_nack" else "ACK"
        return "OK"

    def run(self, profile, emit, should_stop):
        emit("log", f"Simulator scenario: {SCENARIOS.get(self.scenario, self.scenario)}")
        emit("log", f"Supply enabled: {profile.get('vdd', 3.3)} V, limit {profile.get('current_limit_ma')} mA")
        try:
            for test in profile["tests"]:
                name = test["name"]
                emit("step", name)
                t = STEP_TIME.get(name, 0.8)
                if name == "supply_current":
                    for _ in range(4):
                        if not self._wait(t / 4, should_stop):
                            return
                        emit("current", float(self.value(name)))
                elif not self._wait(t, should_stop):
                    return
                v = self.value(name)
                emit("result", name, v)
                if should_stop():
                    return
        finally:
            emit("log", "Supply switched off")
