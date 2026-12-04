"""Run the size-probe ELF on a Cortex-M33 emulator and inspect stack writes.

Optional development tool. Requires unicorn==2.1.4; no firmware dependencies.
"""
import argparse
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_S0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M33)

RAM = 0x20000000
STACK_BYTES = 8192
STACK_TOP = RAM + 0x10000
RETURN = 0x1ff000


def load_probe(elf):
    data = elf.read_bytes()
    if data[:6] != b"\x7fELF\x01\x01":
        raise ValueError("expected the 32-bit little-endian GNU size-probe ELF")
    entry, phoff = struct.unpack_from("<II", data, 24)
    phsize, phcount = struct.unpack_from("<HH", data, 42)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_MCLASS | UC_MODE_THUMB)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M33)
    cpu.mem_map(0, 0x200000)
    cpu.mem_map(RAM, 0x10000)
    for index in range(phcount):
        kind, offset, address, _, size, memsize, _, _ = struct.unpack_from("<8I", data, phoff + index * phsize)
        if kind == 1:
            if address + memsize > RETURN:
                raise ValueError("size-probe segment outside the expected standalone link layout")
            cpu.mem_write(address, data[offset:offset + size])
    return cpu, entry


def score_window(cpu, entry, samples):
    cpu.mem_write(RAM + 0x2000, samples)
    cpu.reg_write(UC_ARM_REG_SP, STACK_TOP)
    cpu.reg_write(UC_ARM_REG_LR, RETURN | 1)
    cpu.reg_write(UC_ARM_REG_R0, RAM)            # workspace
    cpu.reg_write(UC_ARM_REG_R1, RAM + 0x2000)   # input
    cpu.emu_start(entry | 1, RETURN, count=20_000_000)
    if cpu.reg_read(UC_ARM_REG_PC) != RETURN or cpu.reg_read(UC_ARM_REG_SP) != STACK_TOP:
        raise RuntimeError("probe did not return normally")
    bits = cpu.reg_read(UC_ARM_REG_S0)           # hard-float ABI result
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def measure(cpu, entry, name, frames, expected):
    fill = b"\xa5" * STACK_BYTES
    cpu.mem_write(STACK_TOP - STACK_BYTES, fill)
    samples = b"".join(struct.pack("<3h", *xyz) for xyz in frames)
    score = score_window(cpu, entry, samples)
    memory = cpu.mem_read(STACK_TOP - STACK_BYTES, STACK_BYTES)
    first_write = next(i for i, b in enumerate(memory) if b != fill[i])
    print(f"{name}: score={score:.8f} stack_watermark={STACK_BYTES - first_write} bytes")
    if not abs(score - expected) <= 1e-4:
        raise SystemExit("Cortex-M33 score mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    cpu, entry = load_probe(args.elf)
    measure(cpu, entry, "constant", [(123, -422, 1963)] * 250, 0.06161712)

    def triangle(i):
        return abs(i % 30 - 15)

    walk = [(100 * (triangle(i) - 7), 0, 2048 + 100 * (2 * triangle(i + 5) - 15)) for i in range(250)]
    measure(cpu, entry, "periodic", walk, 0.97195488)


if __name__ == "__main__":
    main()
