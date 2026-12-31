# FreeRTOS-Kernel V11.2.0

This directory contains an unmodified subset of the official [FreeRTOS-Kernel source tree](https://github.com/FreeRTOS/FreeRTOS-Kernel/tree/0adc196d4bd52a2d91102b525b0aafc1e14a2386). The annotated [V11.2.0 tag](https://github.com/FreeRTOS/FreeRTOS-Kernel/releases/tag/V11.2.0) resolves to commit `0adc196d4bd52a2d91102b525b0aafc1e14a2386`.

Copyright (C) 2021 Amazon.com, Inc. or its affiliates. All Rights Reserved.
The upstream [MIT license](LICENSE.md) and the notices in the original files apply to this subset.

The retained files cover tasks, lists, queues, the GCC Cortex-M4F port and the headers used by this static build. The kernel includes the timer declarations even when software timers are disabled. Enabling additional kernel features may require more upstream files. The project-specific freestanding C headers and byte operations live outside this directory in [bench/freertos_support](../../bench/freertos_support/).

## Offline verification

All 16 files listed in [SHA256SUMS](SHA256SUMS) were compared against the Git blob IDs from the upstream commit before inclusion. From this directory, run `sha256sum -c SHA256SUMS` or use Python to verify the local copies.

```python
from hashlib import sha256
from pathlib import Path

for line in Path("SHA256SUMS").read_text(encoding="ascii").splitlines():
    expected, filename = line.split("  ", 1)
    if sha256(Path(filename).read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Digest mismatch in {filename}")
print("FreeRTOS source checks passed")
```

To perform an independent comparison, check out the exact upstream commit above in a separate directory and compare each listed path byte for byte. Preserve LF line endings.
