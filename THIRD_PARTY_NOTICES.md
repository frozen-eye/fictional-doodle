# Third-party notices

## Renesas register headers (external build dependency)

The writer includes `R9A07G074.h` and its adjacent `system.h` from Renesas RZ/T
FSP. These files are not vendored in this repository. The inspected headers
carry `Copyright (c) 2020 - 2026 Renesas Electronics Corporation and/or its
affiliates` and SPDX identifier `BSD-3-Clause`. Preserve their notices and
license terms if redistributing the headers or derivative material.
Source: https://github.com/renesas/rz-fsp

## OpenOCD (external runtime dependency)

OpenOCD is a separately installed tool licensed under GPL version 2.
No OpenOCD executable or bundled scripts are redistributed here. The board
configuration refers to OpenOCD's installed `interface/jlink.cfg` and
`target/swj-dp.tcl` files. Installing or redistributing OpenOCD is subject to
its own license terms.
Source: https://github.com/openocd-org/openocd

## Technical references

Arm Cortex-R52 documentation and the Linux SPI NOR SFDP parser were used as
technical references for register/table semantics. Their source text is not
vendored. References are linked in the writer guide.
