"""STM32F103C8T6 LQFP48 pin map (datasheet DS5319, Table 5) and per-pin colouring from a record's test results.

Pin colours: ok / fault / partial / err / untested / power. The GPIO test reports a count of working pins, not which
pin failed, so on a GPIO failure all 16 tested pins are shown as 'partial' (one or more of them failed).
"""
LQFP48 = {
    1: ("VBAT", "Backup supply"), 2: ("PC13", "GPIO (Blue Pill LED)"), 3: ("PC14", "OSC32_IN"), 4: ("PC15", "OSC32_OUT"),
    5: ("PD0", "OSC_IN"), 6: ("PD1", "OSC_OUT"), 7: ("NRST", "Reset"), 8: ("VSSA", "Analog ground"), 9: ("VDDA", "Analog supply"),
    10: ("PA0", "GPIO / ADC0 / WKUP"), 11: ("PA1", "GPIO / ADC1"), 12: ("PA2", "GPIO / USART2_TX"), 13: ("PA3", "GPIO / USART2_RX"),
    14: ("PA4", "GPIO / SPI1_NSS"), 15: ("PA5", "SPI1_SCK"), 16: ("PA6", "SPI1_MISO"), 17: ("PA7", "SPI1_MOSI"),
    18: ("PB0", "GPIO / ADC8"), 19: ("PB1", "GPIO / ADC9"), 20: ("PB2", "BOOT1"), 21: ("PB10", "GPIO / I2C2_SCL"),
    22: ("PB11", "GPIO / I2C2_SDA"), 23: ("VSS_1", "Ground"), 24: ("VDD_1", "Supply"), 25: ("PB12", "GPIO / SPI2_NSS"),
    26: ("PB13", "GPIO / SPI2_SCK"), 27: ("PB14", "GPIO / SPI2_MISO"), 28: ("PB15", "GPIO / SPI2_MOSI"), 29: ("PA8", "GPIO / MCO"),
    30: ("PA9", "USART1_TX"), 31: ("PA10", "USART1_RX"), 32: ("PA11", "USB_DM"), 33: ("PA12", "USB_DP"), 34: ("PA13", "SWDIO"),
    35: ("VSS_2", "Ground"), 36: ("VDD_2", "Supply"), 37: ("PA14", "SWCLK"), 38: ("PA15", "GPIO / JTDI"), 39: ("PB3", "GPIO / JTDO"),
    40: ("PB4", "GPIO / NJTRST"), 41: ("PB5", "GPIO / I2C1_SMBA"), 42: ("PB6", "I2C1_SCL"), 43: ("PB7", "I2C1_SDA"),
    44: ("BOOT0", "Boot mode select"), 45: ("PB8", "GPIO"), 46: ("PB9", "GPIO"), 47: ("VSS_3", "Ground"), 48: ("VDD_3", "Supply"),
}
POWER = {1, 8, 9, 23, 24, 35, 36, 47, 48}


def _test_for(num, name, gpio):
    if num in POWER:
        return "supply_current"
    if name in ("PA13", "PA14", "NRST"):
        return "swd_device_id"
    if name == "BOOT0":
        return "firmware_load"
    if name in ("PA9", "PA10"):
        return "usart1_loopback"
    if name in ("PA5", "PA6", "PA7"):
        return "spi1_transfer"
    if name in ("PB6", "PB7"):
        return "i2c1_ack"
    if name in gpio:
        return "gpio_readback"
    return None


def supported(profile):
    return bool(profile) and profile.get("package") == "LQFP48" and str(profile.get("part_number", "")).startswith("STM32F103")


def pins(profile, results):
    """List of 48 pins with name, function, the test that covers it, its colour state and a tooltip value."""
    gpio = set((profile or {}).get("pins", {}).get("gpio", []))
    by = {r["test_name"]: r for r in results}
    out = []
    for num in range(1, 49):
        name, fn = LQFP48[num]
        test = _test_for(num, name, gpio)
        r = by.get(test) if test else None
        if not test:
            state, value = ("power" if num in POWER else "untested"), "Not tested by ReVIVE"
        elif not r or r["status"] == "NOT_RUN":
            state, value = "untested", "Not run"
        else:
            v = r.get("measured_value")
            value = f"{r.get('label') or test}: {v if v is not None else '—'}{' ' + r['unit'] if r.get('unit') and v is not None else ''}"
            if r["status"] == "PASS":
                state = "ok"
            elif r["status"] == "ERROR":
                state = "err"
            elif test == "gpio_readback":
                state, value = "partial", value + " – one or more of the 16 tested GPIO pins failed (per-pin result not reported)"
            else:
                state = "fault"
        out.append({"n": num, "name": name, "fn": fn, "test": test, "state": state, "value": value})
    return out
