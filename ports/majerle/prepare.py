"""Extract fixed, verified portions of the Nucleo-F413ZH LL example."""

URL = "https://raw.githubusercontent.com/MaJerle/stm32-usart-uart-dma-rx-tx/c242589d766eada3ad1d795630f2b1c2482a2af8/projects/usart_rx_idle_line_irq_F4/src/main.c"
SHA256 = "b1a0467153c33044dc724f41a08ce5a9d3ac6697f4e5112824c3524eb27f543c"
RING = 64


def extract(src: str) -> str:
    """The caller authenticates the raw bytes before normalizing line endings."""
    lines = src.splitlines(keepends=True)
    for number, anchor in (
        (13, "void usart_process_data("),
        (19, "#define ARRAY_LEN("),
        (25, "uint8_t"),
        (26, f"usart_rx_dma_buffer[{RING}];"),
        (83, "usart_rx_check(void) {"),
        (88, "pos = ARRAY_LEN(usart_rx_dma_buffer) - LL_DMA_GetDataLength("),
        (141, "usart_process_data("),
        (156, "}"),
        (198, "LL_DMA_SetMode(DMA1, LL_DMA_STREAM_1, LL_DMA_MODE_CIRCULAR);"),
    ):
        if len(lines) < number or not lines[number - 1].strip().startswith(anchor):
            raise ValueError(f"Unexpected MaJerle source at line {number}")
    spans = [(13, 13), (19, 19), (25, 26), (82, 132), (140, 156)]
    return "\n".join("".join(lines[a - 1:b]) for a, b in spans)
