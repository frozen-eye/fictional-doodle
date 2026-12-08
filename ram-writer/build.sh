#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
: "${FSP_ROOT:?Set FSP_ROOT to the renesas_fsp checkout containing rz/}"
prefix=${CROSS_COMPILE:-arm-none-eabi-}
out=${1:-"$here/build"}
mkdir -p "$out"
"${prefix}gcc" -mcpu=cortex-r52 -marm -mfloat-abi=soft -Os -g \
    -ffreestanding -fno-builtin -fno-common -fno-unwind-tables \
    -fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections \
    -Wall -Wextra -Werror -I"$here" \
    -I"$FSP_ROOT/rz/fsp/src/bsp/cmsis/Device/RENESAS/Include" \
    "$here/start.S" "$here/writer.c" "$here/board.c" \
    -nostdlib -Wl,--build-id=none,--gc-sections,-Map="$out/ram-writer.map" \
    -T"$here/writer.ld" -lgcc -o "$out/ram-writer.elf"
"${prefix}objcopy" -O binary "$out/ram-writer.elf" "$out/ram-writer.bin"
"${prefix}size" "$out/ram-writer.elf"
