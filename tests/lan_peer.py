"""Synthetic (no real device ID or household data) C33 full report for loopback."""

ID = bytes.fromhex("02060401020304")


# Deliberately asymmetric test bytes exercise byte order and trailing zeroes.
SYNTHETIC_FIELD_1C = bytes((0xA5, 0x5A, 0x3C, 0x00))


def report(
    *,
    water=43,
    heating=41,
    enabled=1,
    fast=0,
    activation=0,
    mask=bytes(4),
    status=0,
    acknowledged=False,
):
    values = {
        0x13: bytes([fast]),
        0x14: bytes([water]),
        0x16: bytes([heating]),
        0x18: bytes([enabled]),
        0x19: bytes([activation]),
        0x1F: b"\x03",
        0x20: bytes([status]),
        0x1A: bytes(4),
        0x1B: bytes(4),
        0x1C: SYNTHETIC_FIELD_1C,
        0x1D: mask,
        0x1E: bytes(4),
        2: ID[3:],
    }
    data = ID + bytes((6, 4, 0))
    order = [
        *range(0x10, 0x1A),
        0x27,
        0x28,
        *range(0x1A, 0x1F),
        0x22,
        0x23,
        0x24,
        0x1F,
        0x20,
        0x2B,
        0x29,
        0x2A,
        0x25,
        0x26,
        0x21,
        *range(0x40, 0x4F),
        2,
        3,
        5,
        7,
    ]
    for number in order:
        value = values.get(number, b"\x00")
        data += bytes([number, 6, len(value)]) + value
    if acknowledged:
        data += bytes((4, 7, 0))
    return data
