"""Check one receive restarted inside the first completion callback."""
from engine import integer, require

SCHEMA = "uart-dma/rearm/v1"


def inspect(data):
    """Require a serialized callback, one restart attempt and a known test burst."""
    fields = {"schema", "at_callback", "restart", "after_restart", "after_irq",
              "expected_next", "reported_next"}
    require(type(data) is dict and data.keys() == fields and data["schema"] == SCHEMA,
            "expected a uart-dma/rearm/v1 observation")
    for key in ("at_callback", "after_restart", "after_irq"):
        require(data[key] in ("active", "idle"), f"unsupported receive state: {key}")
    require(data["restart"] in ("ok", "busy"), "unsupported receive restart result")
    require(integer(data["expected_next"], 1, 65535) and
            integer(data["reported_next"], 0, 65535), "invalid second burst length")
    # Locate the earliest failed checkpoint. Length is only the final check.
    if data["restart"] == "busy":
        verdict = "restart-busy"
    elif data["after_restart"] != "active":
        verdict = "restart-not-active"
    elif data["after_irq"] != "active":
        verdict = "reset-on-return"
    elif data["reported_next"] != data["expected_next"]:
        verdict = "next-length"
    else:
        verdict = "ok"
    return dict(verdict=verdict, active_on_entry=data["at_callback"] == "active",
                expected=data["expected_next"], reported=data["reported_next"],
                match=verdict == "ok")
