"""Operator-facing explanation of every fault ReVIVE can report. Edit the text here; no other file needs to change.

Each entry:
  title     short name shown in lists
  meaning   what the finding usually means
  cause     the most likely cause
  affects   what it means for using the chip / board
  action    what the operator should do next
  severity  rework  -> can be repaired, re-inspect and re-test afterwards
            reject  -> do not reuse
            retest  -> no conclusion yet, repeat the check
"""

VISUAL = {
    "solder_bridge": {
        "title": "Solder bridge",
        "meaning": "Solder joins two neighbouring pins or pads that should be separate.",
        "cause": "Too much solder or a dragged iron during rework / desoldering from the scrap board.",
        "affects": "The pins are probably shorted. Do not power the chip until the bridge is removed.",
        "action": "Remove the bridge with flux and solder wick, clean, then inspect and test again.",
        "severity": "rework",
    },
    "excess_solder": {
        "title": "Excess solder",
        "meaning": "A joint carries more solder than needed.",
        "cause": "Heavy hand soldering or leftover solder from removal.",
        "affects": "Can hide a bridge or touch a neighbouring pin; mechanically usually fine.",
        "action": "Remove the excess with solder wick, then inspect again.",
        "severity": "rework",
    },
    "insufficient_solder": {
        "title": "Insufficient solder",
        "meaning": "A joint has too little solder and may not be connected.",
        "cause": "Pad not wetted, or solder pulled away during removal.",
        "affects": "Open or intermittent connection: tests may fail or behave randomly.",
        "action": "Reflow the joint with flux and a little solder, then inspect and test again.",
        "severity": "rework",
    },
    "solder_void": {
        "title": "Solder void",
        "meaning": "A gap or bubble inside a solder joint.",
        "cause": "Trapped flux or gas while soldering.",
        "affects": "Usually harmless for a test; weakens the joint over time. Low-confidence class for this model.",
        "action": "Note it. Reflow if the joint carries current or vibration.",
        "severity": "note",
    },
    "missing_component": {
        "title": "Missing component",
        "meaning": "A pad has no part on it where one is expected.",
        "cause": "Part lost during recovery or never fitted.",
        "affects": "The board circuit is incomplete (e.g. a missing decoupling capacitor can make the MCU unstable).",
        "action": "Fit the missing part, then inspect and test again.",
        "severity": "rework",
    },
    "shifted_component": {
        "title": "Shifted component",
        "meaning": "A part sits off its pads.",
        "cause": "Moved while hot during removal or rework.",
        "affects": "Possible open joint or short to a neighbouring pad.",
        "action": "Reflow and re-align the part, then inspect and test again.",
        "severity": "rework",
    },
    "burn": {
        "title": "Burn mark",
        "meaning": "Discoloured or charred area on the board or a part.",
        "cause": "Over-current, short circuit or overheating in the original device.",
        "affects": "The chip near the burn may be internally damaged even if it still responds.",
        "action": "Do not reuse parts from the burnt area.",
        "severity": "reject",
    },
    "physical_damage": {
        "title": "Physical damage",
        "meaning": "Cracked, chipped or broken part, pad or board.",
        "cause": "Mechanical stress during recovery, or damage in the original device.",
        "affects": "Cracks in a package can let moisture in and fail later.",
        "action": "Do not reuse the damaged part.",
        "severity": "reject",
    },
    "oxidation": {
        "title": "Oxidation / corrosion",
        "meaning": "Dull or green deposits on pins or pads.",
        "cause": "Moisture or long storage.",
        "affects": "Poor solderability and contact. Not evaluated on test data for this model.",
        "action": "Clean the pins; reject if corrosion is heavy.",
        "severity": "note",
    },
}

CHECKS = {  # visual checks that did not give a usable answer
    "image_quality": {
        "title": "Photo not usable",
        "meaning": "The photo is blurred, too dark, too bright or too small to inspect reliably.",
        "cause": "Camera shake, poor light or a photo taken from too far away.",
        "affects": "No visual conclusion is possible from this photo.",
        "action": "Take a sharp, well-lit close-up of the chip and its pins, then inspect again.",
        "severity": "retest",
    },
    "solder_defects": {
        "title": "Defect detector did not run",
        "meaning": "The solder / assembly detector could not run on this photo.",
        "cause": "Model not installed, or the photo was rejected first.",
        "affects": "No visual conclusion is possible.",
        "action": "Fix the photo or install the model (Settings shows its status), then inspect again.",
        "severity": "retest",
    },
}

ELECTRICAL = {
    "supply_current": {
        "title": "Supply current out of range",
        "meaning": "The chip draws too much (or too little) current at 3.3 V.",
        "cause": "Too high: internal short or latch-up. Too low: not connected or dead die.",
        "affects": "A high-current part can damage the board it is fitted to.",
        "action": "Do not reuse. Check the socket contacts first if the current is near zero.",
        "severity": "reject",
    },
    "swd_device_id": {
        "title": "Device ID mismatch or no SWD response",
        "meaning": "The debug port returned a different device ID, or did not answer.",
        "cause": "Different or remarked part (mismatch), dead core or read-out protection (no answer).",
        "affects": "The part is not the confirmed STM32F103C8T6, or cannot be accessed.",
        "action": "Mismatch: do not reuse as this part. No answer: reseat the chip and test again.",
        "severity": "reject",
    },
    "flash_size": {
        "title": "Flash size mismatch",
        "meaning": "The flash-size register does not show 64 KB.",
        "cause": "Different variant (e.g. CB = 128 KB) or a remarked part.",
        "affects": "The part is not what its marking says.",
        "action": "Do not reuse as STM32F103C8T6.",
        "severity": "reject",
    },
    "firmware_load": {
        "title": "Diagnostic firmware did not load",
        "meaning": "The test program could not be written to SRAM and started.",
        "cause": "Damaged SRAM, debug access problem or poor contact.",
        "affects": "The remaining interface tests cannot run.",
        "action": "Reseat and test again; reject if it repeats.",
        "severity": "reject",
    },
    "gpio_readback": {
        "title": "GPIO pins failed readback",
        "meaning": "Some of the 16 tested GPIO pins did not drive or read back correctly.",
        "cause": "Damaged output drivers or input buffers (ESD, over-voltage), or bent / open pins.",
        "affects": "The failed pins cannot be trusted in a design.",
        "action": "Do not reuse (or only where those pins are unused, at your own risk).",
        "severity": "reject",
    },
    "usart1_loopback": {
        "title": "USART1 loopback errors",
        "meaning": "Bytes sent on PA9 were not received correctly on PA10.",
        "cause": "Damaged USART pins or peripheral.",
        "affects": "USART1 is not usable.",
        "action": "Do not reuse.",
        "severity": "reject",
    },
    "spi1_transfer": {
        "title": "SPI1 transfer errors",
        "meaning": "Bytes exchanged on PA5-PA7 came back wrong.",
        "cause": "Damaged SPI pins or peripheral.",
        "affects": "SPI1 is not usable.",
        "action": "Do not reuse.",
        "severity": "reject",
    },
    "i2c1_ack": {
        "title": "I²C1 no acknowledge",
        "meaning": "The I²C1 test device did not acknowledge on PB6/PB7.",
        "cause": "Damaged I²C pins or peripheral.",
        "affects": "I²C1 is not usable.",
        "action": "Do not reuse.",
        "severity": "reject",
    },
    "_not_run": {
        "title": "Test not run",
        "meaning": "This test did not run because the sequence stopped earlier.",
        "cause": "An earlier test failed, the station stopped, or the operator aborted.",
        "affects": "No conclusion about this function.",
        "action": "Look at the first failed test above.",
        "severity": "retest",
    },
    "_error": {
        "title": "No response",
        "meaning": "The station could not complete this measurement.",
        "cause": "Poor socket contact, controller error or dead chip.",
        "affects": "No conclusion about this function.",
        "action": "Reseat the chip and test again.",
        "severity": "retest",
    },
    "_overcurrent": {
        "title": "Over-current trip",
        "meaning": "The supply current went above the profile limit and the test was stopped.",
        "cause": "Internal short, latch-up, or a solder bridge on the supply pins.",
        "affects": "Powering this chip again can damage it or the board.",
        "action": "Do not reuse. Inspect for solder bridges first if the chip is still on a board.",
        "severity": "reject",
    },
}


def visual(cls):
    return VISUAL.get(cls) or {"title": cls, "meaning": "", "cause": "", "affects": "", "action": "", "severity": "note"}


def check(name):
    return CHECKS.get(name) or CHECKS["solder_defects"]


def electrical(test_name, status):
    if status == "NOT_RUN":
        return ELECTRICAL["_not_run"]
    if status == "ERROR":
        return ELECTRICAL["_error"]
    return ELECTRICAL.get(test_name) or {"title": test_name, "meaning": "", "cause": "", "affects": "",
                                         "action": "Do not reuse.", "severity": "reject"}
