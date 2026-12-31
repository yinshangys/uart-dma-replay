"""Pinned NUCLEO-F446RE reception example. The caller verifies the original bytes."""

URL = "https://raw.githubusercontent.com/STMicroelectronics/STM32CubeF4/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c"
SHA256 = "2af267063c0cb12f25665b8548d203a7f4f7f5defac9fde110085e2d0ee668dd"
RING = 20  # Inc/main.h, line 62


def extract(src: str) -> str:
    """Use the original buffers, pointer swap, cursor math and byte-copy loops."""
    globals_begin = src.index("uint8_t aRXBufferUser[RX_BUFFER_SIZE];")
    globals_end = src.index("/* USER CODE END PV */", globals_begin)
    callback_begin = src.index("void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *huart, uint16_t Size)\n{")
    callback_end = src.index("\n}", callback_begin) + 2
    callback = src[callback_begin:callback_end]
    # Move only the state declaration so rx_reset can start a fresh stream.
    state = "  static uint8_t old_pos = 0;\n"
    if callback.count(state) != 1:
        raise ValueError("Unexpected CubeF4 callback state declaration")
    return (f"#define RX_BUFFER_SIZE {RING}\n" + src[globals_begin:globals_end]
            + state.lstrip() + callback.replace(state, "", 1) + "\n")
