# RZ/T2M xSPI NOR RAM Flash Writer

Standalone RAM flash writer for Renesas RSK+RZ/T2M IC21 xSPI NOR using
OpenOCD and J-Link OB. A Python CLI supports flash identification, read,
4 KiB sector erase, programming and verification.

## Status

Experimental. ARM cross-build and 27 Python tests plus a fake-NOR C suite pass.
CPU preparation, JEDEC/SFDP probe and a 256-byte read have been reported
successful on hardware. Erase/program and full-flash reads remain unverified.
Reads currently use 8-byte SPI transfers and are slow for large backups.

## Build and test

Requires GNU Arm Embedded GCC and the Renesas RZ/T FSP register headers.
The FSP runtime is not linked. See the [complete guide](ram-writer/README.md)
for header setup, board prerequisites and OpenOCD installation requirements.

```sh
export FSP_ROOT=/path/to/rz-fsp/rzt
bash ram-writer/build.sh
bash ram-writer/test.sh
```

OpenOCD must support both `jlink` and `armv8r`; the ordinary upstream 0.12.0
release does not provide `armv8r`. The tested attach setup uses xPack 0.12.0-7.
Follow the guide for `prepare-cpu`, mandatory OpenOCD restart, probe and backup
before attempting destructive operations. The tool takes over CPU0 and xSPI0;
it cannot resume the interrupted firmware. It writes raw images and does not
generate Renesas ROM boot headers.

## License

Project code is licensed under [MIT](LICENSE). Renesas headers and OpenOCD
are external dependencies and retain their own licenses. See
[third-party notices](THIRD_PARTY_NOTICES.md).
