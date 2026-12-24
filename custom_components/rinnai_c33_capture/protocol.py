"""Bounded FA D4 stream framing, independent of TCP read boundaries."""

import re
from dataclasses import dataclass

from .schedule import encode_hours

DHW_MIN_C = 30
DHW_MAX_C = 65
HEATING_TEMPERATURE = 0x16
HEATING_MIN_C = 35
HEATING_MAX_C = 60


@dataclass(frozen=True)
class Field:
    number: int
    operation: int
    value: bytes


class FrameError(ValueError):
    pass


def fields(frame: bytes) -> list[Field]:
    if len(frame) < 8 or frame[:2] != b"\xfa\xd4":
        raise FrameError("invalid frame header")
    if int.from_bytes(frame[6:8], "little") != len(frame) - 8:
        raise FrameError("payload length mismatch")
    result, offset = [], 8
    while offset < len(frame):
        if offset + 3 > len(frame):
            raise FrameError("truncated TLV header")
        number, operation, size = frame[offset : offset + 3]
        offset += 3
        if offset + size > len(frame):
            raise FrameError("TLV length exceeds payload")
        result.append(Field(number, operation, frame[offset : offset + size]))
        offset += size
    return result


class Decoder:
    def __init__(self, max_payload=4096):
        self.buffer = bytearray()
        self.max_payload = max_payload
        self.discarded = 0

    def feed(self, data: bytes) -> list[list[Field]]:
        self.buffer.extend(data)
        result = []
        while len(self.buffer) >= 2:
            at = self.buffer.find(b"\xfa\xd4")
            if at < 0:
                keep = int(self.buffer[-1] == 0xFA)
                self.discarded += len(self.buffer) - keep
                self.buffer = self.buffer[-1:] if keep else bytearray()
                break
            if at:
                self.discarded += at
                del self.buffer[:at]
            if len(self.buffer) < 8:
                break
            size = int.from_bytes(self.buffer[6:8], "little")
            if size > self.max_payload:
                raise FrameError("frame exceeds bounded payload limit")
            if len(self.buffer) < 8 + size:
                break
            raw = bytes(self.buffer[: 8 + size])
            del self.buffer[: 8 + size]
            result.append(fields(raw))
        return result


def whole_celsius(value: object) -> int:
    """Convert integer-valued HA inputs without rounding fractional strings."""
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        # Converting a decimal string to float first can erase a small fraction.
        text = value.strip()
        if re.fullmatch(r"[+-]?[0-9]+(?:[.]0+)?", text):
            return int(text.partition(".")[0])
    raise ValueError("Temperature must be a whole number of degrees Celsius")


def command_frame(field: int, value: int) -> bytes:
    if type(value) is not int:
        raise ValueError("integer command value required")
    if field == 0x14:
        if not DHW_MIN_C <= value <= DHW_MAX_C:
            raise ValueError("DHW target must be between 30 and 65 C")
    elif field == HEATING_TEMPERATURE:
        if not HEATING_MIN_C <= value <= HEATING_MAX_C:
            raise ValueError("采暖设定温度须在 35–60℃ 之间")
    elif field in (0x13, 0x18):
        if value not in (0, 1):
            raise ValueError("switch value must be 0 or 1")
    else:
        raise ValueError("unsupported control field")
    return bytes.fromhex("fad49f37ffff0400") + bytes([field, 0x0E, 1, value])


def custom1_frames(hours: list[int]) -> bytes:
    """The two original-app frames, in captured order; never a generic writer."""
    mask = encode_hours(hours)
    if not hours:
        raise ValueError("empty native plans have not been verified")
    return (
        bytes.fromhex("fad49f37ffff04001f0e0103") + bytes.fromhex("fad49f37ffff07001d0e04") + mask
    )


def custom1_activation_frame(enabled: bool) -> bytes:
    """The reservation switch observed for this controller's Custom 1 profile."""
    if type(enabled) is not bool:
        raise ValueError("reservation activation must be boolean")
    return bytes.fromhex("fad49f37ffff0400190e01") + bytes([3 if enabled else 0])
