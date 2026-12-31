"""Collect checked reports for the CLI and the portable workbench."""
from engine import read_json
from incidents import betaflight, c5, zephyrpipe, f4, h7, majerle, match, rtthread, zephyr

MODULES = {"h7": h7, "f4": f4, "majerle": majerle,
           "rtthread": rtthread, "zephyr": zephyr, "betaflight": betaflight,
           "c5": c5, "zephyrpipe": zephyrpipe}


def collect(native=False, offline=False, case=None):
    if case is not None and case not in MODULES:
        raise ValueError(f"unknown case: {case}")
    reports = {}
    for key, module in MODULES.items():
        if case is not None and key != case:
            continue
        saved = read_json(module.RESULT)
        module.check(saved)
        if native:
            current = module.run(offline=offline)
            match(current, saved, key)
            reports[key] = current
        else:
            reports[key] = saved
    return reports
