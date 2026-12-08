# CMake build

Status: Planned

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
