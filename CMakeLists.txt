cmake_minimum_required(VERSION 3.20)
project(rzt2m_ram_writer VERSION 0.1.0 LANGUAGES C ASM)

option(RAM_WRITER_BUILD_FIRMWARE "Build the Cortex-R52 firmware" ON)
if(CMAKE_CROSSCOMPILING)
    set(BUILD_TESTING OFF CACHE BOOL "Build native tests (use a separate host build)")
endif()
include(CTest)

if(RAM_WRITER_BUILD_FIRMWARE)
    if(NOT CMAKE_CROSSCOMPILING OR NOT CMAKE_C_COMPILER_ID STREQUAL "GNU")
        message(FATAL_ERROR
            "Firmware requires cmake/arm-none-eabi.cmake. For native tests use -DRAM_WRITER_BUILD_FIRMWARE=OFF.")
    endif()
    set(FSP_ROOT "$ENV{FSP_ROOT}" CACHE PATH "FSP root containing rz/ (rzt/ in unified rz-fsp)")
    set(fsp_include "${FSP_ROOT}/rz/fsp/src/bsp/cmsis/Device/RENESAS/Include")
    if(NOT EXISTS "${fsp_include}/R9A07G074.h" OR NOT EXISTS "${fsp_include}/system.h")
        message(FATAL_ERROR "FSP_ROOT must contain rz/fsp/src/bsp/cmsis/Device/RENESAS/Include/R9A07G074.h and system.h")
    endif()
    if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
        set(CMAKE_BUILD_TYPE MinSizeRel CACHE STRING "Build type" FORCE)
    endif()
    add_executable(ram-writer
        ram-writer/start.S ram-writer/writer.c ram-writer/board.c)
    set_target_properties(ram-writer PROPERTIES SUFFIX ".elf" C_STANDARD 11 C_STANDARD_REQUIRED YES)
    target_include_directories(ram-writer PRIVATE ram-writer "${fsp_include}")
    target_compile_options(ram-writer PRIVATE
        -mcpu=cortex-r52 -marm -mfloat-abi=soft -g
        $<$<CONFIG:Debug>:-Og> $<$<NOT:$<CONFIG:Debug>>:-Os>
        -ffreestanding -fno-builtin -fno-common -fno-unwind-tables
        -fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections
        -Wall -Wextra -Werror)
    target_link_options(ram-writer PRIVATE
        -mcpu=cortex-r52 -marm -mfloat-abi=soft -nostdlib
        "-T${CMAKE_CURRENT_SOURCE_DIR}/ram-writer/writer.ld"
        -Wl,--build-id=none,--gc-sections
        "-Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/ram-writer.map")
    target_link_libraries(ram-writer PRIVATE gcc)
    set_property(TARGET ram-writer APPEND PROPERTY LINK_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/ram-writer/writer.ld")
    add_custom_command(OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/ram-writer.bin"
        COMMAND "${CMAKE_OBJCOPY}" -O binary "$<TARGET_FILE:ram-writer>"
                "${CMAKE_CURRENT_BINARY_DIR}/ram-writer.bin"
        DEPENDS ram-writer VERBATIM COMMENT "Creating ram-writer.bin")
    add_custom_target(ram-writer-bin ALL DEPENDS "${CMAKE_CURRENT_BINARY_DIR}/ram-writer.bin")
    add_custom_command(TARGET ram-writer POST_BUILD
        COMMAND "${ARM_SIZE}" "$<TARGET_FILE:ram-writer>" VERBATIM)
endif()

if(BUILD_TESTING)
    if(CMAKE_CROSSCOMPILING)
        message(FATAL_ERROR "CTest model tests need a separate native build with RAM_WRITER_BUILD_FIRMWARE=OFF")
    endif()
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_executable(writer-model-test ram-writer/writer.c ram-writer/tests/test_writer.c)
    set_target_properties(writer-model-test PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED YES)
    target_compile_definitions(writer-model-test PRIVATE WRITER_TEST)
    target_include_directories(writer-model-test PRIVATE ram-writer)
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(writer-model-test PRIVATE -Wall -Wextra -Werror -UNDEBUG)
    endif()
    add_test(NAME writer-model COMMAND writer-model-test)
    add_test(NAME python-client
        COMMAND "${Python3_EXECUTABLE}" -m unittest discover
                -s "${CMAKE_CURRENT_SOURCE_DIR}/ram-writer/tests" -p "test_*.py" -v)
    set_tests_properties(python-client PROPERTIES ENVIRONMENT "PYTHONDONTWRITEBYTECODE=1")
endif()
