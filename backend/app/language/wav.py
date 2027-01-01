"""Reading a WAV file's own account of itself.

A recording arrives as bytes from a browser, and two things have to be known
before it is sent anywhere or kept: that it is a WAV at all, and how long it
runs. Both are in the first few dozen bytes. Read by hand rather than with the
standard library's `wave`, which refuses the float and "extensible" headers
that browsers and phones commonly write.
"""
import struct
from typing import Optional


class Clip:
    """What a WAV header says: how long, how fast, how wide."""

    def __init__(self, seconds: float, rate: int, channels: int, bits: int,
                 data_at: int, data_bytes: int, block: int):
        self.seconds = seconds
        self.rate = rate
        self.channels = channels
        self.bits = bits
        self.data_at = data_at          # where the samples start
        self.data_bytes = data_bytes
        self.block = block              # bytes per moment, all channels


# What a recording of speech can sensibly be. A header outside these is not
# taken at its word: the length of a clip is worked out from them, and a
# header that claims a byte rate of four thousand million makes three minutes
# of audio measure as a thousandth of a second.
RATES = (8000, 48000)
CHANNELS = (1, 2)
BITS = (8, 16, 24, 32)
# A WAV from a recorder has three or four chunks. A file made of thousands of
# empty ones is not a recording, and walking them all is work done for nobody.
MAX_CHUNKS = 64


def describe(data: bytes) -> Optional[Clip]:
    """The clip a WAV header describes, or None if this is not a WAV we will
    take.

    The length is worked out here, from the samples actually present and the
    sample rate, channels and width the header gives -- never from the byte
    rate or the length field the header declares, both of which are the
    sender's to write. A recorder that streams writes zero or 0xFFFFFFFF as
    the length, and the samples present are what will be listened to.
    """
    if (not data or len(data) < 44 or data[:4] != b"RIFF"
            or data[8:12] != b"WAVE"):
        return None
    rate = channels = bits = 0
    at, seen = 12, 0
    while at + 8 <= len(data):
        seen += 1
        if seen > MAX_CHUNKS:
            return None
        name = data[at:at + 4]
        size = struct.unpack("<I", data[at + 4:at + 8])[0]
        body = at + 8
        if name == b"fmt " and size >= 16 and body + 16 <= len(data):
            _, channels, rate, _, _, bits = struct.unpack(
                "<HHIIHH", data[body:body + 16])
        elif name == b"data":
            if (not RATES[0] <= rate <= RATES[1] or channels not in CHANNELS
                    or bits not in BITS):
                return None
            block = channels * bits // 8
            present = min(size, len(data) - body)
            if size in (0, 0xFFFFFFFF):
                present = len(data) - body
            present -= present % block
            return Clip(present / float(rate * block), rate, channels, bits,
                        body, present, block)
        # Chunks are padded to an even length.
        at = body + size + (size & 1)
    return None


def only_the_clip(data: bytes, clip: Clip) -> bytes:
    """The file with nothing after the samples that were measured.

    A header can say "one second of sound" and be followed by minutes of it.
    What is kept and what is sent on is the part that was measured, with the
    two length fields put right so that whatever reads it next agrees.
    """
    end = clip.data_at + clip.data_bytes
    out = bytearray(data[:end])
    out[4:8] = struct.pack("<I", len(out) - 8)
    out[clip.data_at - 4:clip.data_at] = struct.pack("<I", clip.data_bytes)
    return bytes(out)
