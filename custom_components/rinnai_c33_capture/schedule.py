"""Encoding and decoding of observed native hourly schedule bitmaps.

Field 1d was matched against the owner's original-app Custom 1 screenshot.
The value is a little-endian uint32; bits 23 down to 0 denote hours 0..23.
Only the two observed Custom 1 activation states are decoded.
"""


def custom1_enabled(fields: dict[str, str]) -> bool | None:
    """Return the reported activation of the remembered Custom 1 profile."""
    if fields.get("1f") != "03":
        return None
    return {"00": False, "03": True}.get(fields.get("19"))


def encode_hours(hours: list[int]) -> bytes:
    if not isinstance(hours, list) or len(hours) > 24:
        raise ValueError("hours must be a list of at most 24 integers")
    if any(type(h) is not int or not 0 <= h <= 23 for h in hours):
        raise ValueError("hours must be integers from 0 through 23")
    if len(set(hours)) != len(hours):
        raise ValueError("duplicate hours are not allowed")
    return sum(1 << (23 - h) for h in hours).to_bytes(4, "little")


def decode_hours(value: bytes) -> list[int]:
    if len(value) != 4:
        raise ValueError("native schedule requires four bytes")
    mask = int.from_bytes(value, "little")
    if mask & 0xFF000000:
        raise ValueError("unverified high schedule bits")
    return [hour for hour in range(24) if mask & (1 << (23 - hour))]


def format_intervals(hours: list[int]) -> str:
    """Group consecutive selected hour slots without assuming recurrence."""
    if not hours:
        return "未选择时段"
    intervals = []
    start = previous = hours[0]
    for hour in hours[1:]:
        if hour != previous + 1:
            intervals.append(f"{start:02d}:00–{previous + 1:02d}:00")
            start = hour
        previous = hour
    intervals.append(f"{start:02d}:00–{previous + 1:02d}:00")
    return "、".join(intervals)
