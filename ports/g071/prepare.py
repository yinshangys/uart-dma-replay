"""Slice functions only after the runner has checked every pinned SHA-256."""
_BASE = ("https://raw.githubusercontent.com/karlyamashita/"
         "Nucleo-G071RB_UART_DMA_Idle_Circular/"
         "2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/")
URL = _BASE + "UART_DMA_Idle_Circular_Drv_STM32.c"
SHA256 = "eea03d6b5daf23dc085e2ccfbcf7e8cd02322a18b7e16adb6e03676ba2575cea"
EXTRA_SOURCES = (
    (_BASE + "HAL_Callbacks.c", "56ce48c3db6b0a72027a670a8d96114e543c49cd0e404ba2ee3753df52b9d766"),
    (_BASE + "RingBuffer.c", "37825c955e7c57d5209163c0c82a75464bde2475af37b7c7f33f7c40732bcb26"),
)
RING = 16


def extract(src: str) -> str:
    """Input order is the driver, the active callback, and RingBuffer.c."""
    def function(text, signature):
        start = text.index("\n" + signature) + 1
        return text[start:text.index("\n}", start) + 2]

    # The driver also contains a commented-out tutorial callback. Anchor to
    # the separate HAL_Callbacks.c banner so only the compiled code is used.
    active = src[src.index(" * HAL_Callbacks.c"):]
    return "\n\n".join((
        function(src, "uint32_t UART_DMA_GetSize("),
        function(active, "void RingBuff_Ptr_Input("),
        function(active, "void RingBuff_Ptr_Output("),
        function(active, "void HAL_UARTEx_RxEventCallback("),
    )) + "\n"
