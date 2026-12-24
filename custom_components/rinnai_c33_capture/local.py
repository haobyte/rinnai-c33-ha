"""Experimental C33 LAN endpoint for one configured controller, no outbound socket."""

from __future__ import annotations

from .protocol import Field, FrameError

# Only the header variants observed in this C33's ordinary service replies.
# We don't assume the two varying bytes are optional or compute new variants.
_HEADERS = {
    3: b"\x1c\x1f",
    6: b"\xf2\x61",
    9: b"\xcb\x52",
    12: b"\xc4\x7c",
    10: b"\x28\xb4",
    19: b"\xa0\x26",
    151: b"\x7f\xb7",
}
# Read-only request seen once on each new connection in the complete traces.
OPENING_QUERY = bytes.fromhex("fad41134ffff0300020c00")


def response_payload(fields: list[Field], now: int) -> bytes:
    """Preserve report order and duplicates. Never echo device IDs or settings."""
    payload = bytearray()
    for field in fields:
        if field.operation == 6:
            payload.extend((field.number, 0x0F, 0))
        elif field.number == 6 and field.operation == 4 and not field.value:
            payload.extend(b"\x06\x0d\x04" + now.to_bytes(4, "little"))
        elif (field.number == 2 and field.operation == 5 and len(field.value) == 4) or (
            field.operation == 7 and not field.value
        ):
            continue
        else:
            raise FrameError("unsupported local message")
    return bytes(payload)


class UnsupportedReplySize(FrameError):
    pass


def wrap_reply(payload: bytes) -> bytes:
    """Frame an observed response size; unknown sizes must not be guessed."""
    tag = _HEADERS.get(len(payload))
    if tag is None:
        raise UnsupportedReplySize(f"unsupported local response length {len(payload)}")
    return b"\xfa\xd4" + tag + b"\xff\xff" + len(payload).to_bytes(2, "little") + payload


def reply(fields: list[Field], device_id: bytes, now: int, *, initial=False) -> bytes:
    if not fields or fields[0] != Field(2, 6, device_id):
        raise FrameError("missing or unexpected controller identity")
    if any(
        item.number == 2 and (item.operation not in (5, 6) or item.value != device_id)
        for item in fields
    ):
        raise FrameError("inconsistent controller identity")
    payload = response_payload(fields, now)
    # The partial start-up reports captured on this remote included a read
    # alongside the reply. Do not append a read to regular push notifications.
    layout = [(f.number, f.operation) for f in fields]
    if (initial and layout == [(2, 6), (0x42, 6), (0x43, 6)]) or layout == [
        (2, 6),
        (6, 4),
        (0x42, 6),
        (0x43, 6),
        (2, 5),
    ]:
        payload += bytes((4, 14, 0))
    return wrap_reply(payload)


def reply_stream(fields: list[Field], device_id: bytes, now: int, *, initial=False) -> bytes:
    """Keep known replies intact. Group larger status-only bursts into bounded replies."""
    try:
        return reply(fields, device_id, now, initial=initial)
    except UnsupportedReplySize:
        # reply() already validated identity, field operations and lengths.
        # Do not synthesize new header variants or setting operations.
        if len(fields) > 64:
            raise FrameError("oversize LAN status burst")
        payload = response_payload(fields, now)
        parts = []
        if payload[3:6] == bytes((6, 13, 4)):
            parts.append(wrap_reply(payload[:10]))  # controller status and time
            payload = payload[10:]
        if len(payload) % 3 or any(
            payload[i + 1 : i + 3] != b"\x0f\x00" for i in range(0, len(payload), 3)
        ):
            raise FrameError("unexpected LAN status sequence")
        parts += [wrap_reply(payload[i : i + 12]) for i in range(0, len(payload), 12)]
        return b"".join(parts)
