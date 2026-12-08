# CMake build

Status: Implemented

## Goal and design
Add a root CMakeLists.txt and explicit GNU Arm toolchain file. Firmware mode
builds freestanding Cortex-R52 ARM/soft-float code and emits ELF, binary and
map artifacts, with linker script dependencies and FSP header validation.
Native mode builds/runs the fake-NOR C suite and Python tests through CTest.
Keep the existing build.sh command working as a wrapper around CMake.
Do not mix native executable tests with a cross-compiled firmware build.

## Verification
Configure/build ARM with the available GNU Arm 13.3.1 toolchain, inspect ELF
entry/layout, build native tests and run CTest, exercise missing-header errors,
and verify changing writer.ld triggers relinking. Keep generated files ignored.
No hardware execution or speed claim is part of build-system validation.


## Implemented and verified
Root `CMakeLists.txt` builds `ram-writer.elf`, `.bin` and `.map` using
`cmake/arm-none-eabi.cmake`, FSP_ROOT header validation and an optional
ARM_TOOLCHAIN_BIN. The existing build.sh delegates to CMake. Cross tests are
disabled by default; a separate native build with RAM_WRITER_BUILD_FIRMWARE=OFF
registers the C NOR model and Python suite in CTest, with assertions enabled
also in Release builds. Generated build directories remain ignored.

Verified GNU Arm 13.3.1 firmware builds with Unix Makefiles and Ninja, native
GCC Release build with Ninja, and both CTest entries (39 Python tests plus the
C suite). Missing FSP headers produce the intended configure diagnostic.
Touching writer.ld triggers firmware relink. ELF entry and BTCM layout were
inspected. `git diff --check` passes. The intentional freestanding RWX LOAD
warning remains documented. Multi-configuration IDE generators and native
Windows/MSVC builds were not exercised; tested commands use Linux/WSL.
