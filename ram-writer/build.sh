#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
: "${FSP_ROOT:?Set FSP_ROOT to the FSP directory containing rz/}"
prefix=${CROSS_COMPILE:-arm-none-eabi-}
compiler=$(command -v "${prefix}gcc")
toolchain_bin=$(dirname -- "$compiler")
out=${1:-"$here/build"}
cmake -S "$here/.." -B "$out" \
    -DCMAKE_TOOLCHAIN_FILE="$here/../cmake/arm-none-eabi.cmake" \
    -DARM_TOOLCHAIN_BIN="$toolchain_bin" -DFSP_ROOT="$FSP_ROOT" \
    -DRAM_WRITER_BUILD_FIRMWARE=ON -DBUILD_TESTING=OFF
cmake --build "$out" --parallel
