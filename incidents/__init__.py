"""Offline checks and opt-in host probes for public UART incidents."""
from engine import require


def match(value, expected, path="result"):
    """Compare the whole JSON tree, including types (True must not match 1)."""
    require(type(value) is type(expected), f"{path}: wrong type")
    if isinstance(expected, dict):
        require(value.keys() == expected.keys(), f"{path}: wrong fields")
        for key, child in expected.items():
            match(value[key], child, f"{path}.{key}")
    elif isinstance(expected, list):
        require(len(value) == len(expected), f"{path}: wrong list length")
        for i, child in enumerate(expected):
            match(value[i], child, f"{path}[{i}]")
    else:
        require(value == expected, f"{path}: expected {expected!r}")
