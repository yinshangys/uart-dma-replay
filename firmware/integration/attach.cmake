# Include from an existing STM32CubeMX CMake project (CMake >= 3.18).
# The parent owns the startup code, MCU definition, HAL and FreeRTOS targets.
function(udr_add_receiver target)
    if(NOT TARGET "${target}")
        message(FATAL_ERROR "Pass an existing Cube application target")
    endif()
    set(dir "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
    target_compile_features("${target}" PRIVATE c_std_11)
    target_include_directories("${target}" PRIVATE "${dir}" "${dir}/..")
    target_sources("${target}" PRIVATE "${dir}/cube_rx.c" "${dir}/receiver.c")
endfunction()
