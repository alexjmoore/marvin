"""Standard Intel/DVI IMA-ADPCM 16kHz mono codec matching Marvin CoreS3 firmware bit-for-bit.

Packet framing (AUDIO_UP & AUDIO_DOWN):
    6-byte little-endian header: ``<HhBB``
        - ``uint16_le seq``       : packet sequence number (0..65535 wrapping)
        - ``int16_le predictor``  : IMA-ADPCM predictor state BEFORE nibble 0 of byte 0
        - ``uint8 index``         : IMA-ADPCM step index (0..88) BEFORE nibble 0 of byte 0
        - ``uint8 reserved``      : 0
    Followed by N ADPCM bytes (default 200 bytes = 400 PCM samples = 25ms @ 16kHz).
    Nibble order: low nibble (byte & 0x0F) first, then high nibble ((byte >> 4) & 0x0F).
"""

from __future__ import annotations

import array
import struct
import sys
from dataclasses import dataclass
from typing import Iterable, Sequence

PACKET_HEADER_FMT = "<HhBB"
PACKET_HEADER_SIZE = struct.calcsize(PACKET_HEADER_FMT)  # 6 bytes
DEFAULT_ADPCM_PAYLOAD_BYTES = 200  # 400 samples = 25ms at 16kHz mono
DEFAULT_SAMPLES_PER_PACKET = DEFAULT_ADPCM_PAYLOAD_BYTES * 2

INDEX_TABLE: tuple[int, ...] = (
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
)

STEP_TABLE: tuple[int, ...] = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)


def _clamp_int16(val: int) -> int:
    if val > 32767:
        return 32767
    if val < -32768:
        return -32768
    return val


def _clamp_index(idx: int) -> int:
    if idx < 0:
        return 0
    if idx > 88:
        return 88
    return idx


def pcm_bytes_to_samples(pcm_bytes: bytes | bytearray | memoryview) -> array.array:
    """Convert little-endian signed 16-bit PCM bytes into an array('h')."""
    if len(pcm_bytes) % 2 != 0:
        raise ValueError(f"PCM byte length must be even, got {len(pcm_bytes)}")
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def samples_to_pcm_bytes(samples: Sequence[int] | array.array) -> bytes:
    """Convert signed 16-bit PCM samples into little-endian int16 bytes."""
    if isinstance(samples, array.array) and samples.typecode == "h":
        arr = array.array("h", samples)
    else:
        arr = array.array("h", (_clamp_int16(int(s)) for s in samples))
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


@dataclass
class AdpcmState:
    """Mutable Intel/DVI IMA-ADPCM coder state."""

    predictor: int = 0
    index: int = 0

    def reset(self, predictor: int = 0, index: int = 0) -> None:
        self.predictor = _clamp_int16(int(predictor))
        self.index = _clamp_index(int(index))


@dataclass(frozen=True)
class AdpcmPacket:
    """Parsed AUDIO_UP / AUDIO_DOWN packet."""

    seq: int
    predictor: int
    index: int
    reserved: int
    payload: bytes

    def to_bytes(self) -> bytes:
        header = struct.pack(
            PACKET_HEADER_FMT,
            self.seq & 0xFFFF,
            _clamp_int16(self.predictor),
            _clamp_index(self.index),
            self.reserved & 0xFF,
        )
        return header + self.payload

    @classmethod
    def from_bytes(cls, data: bytes | bytearray | memoryview) -> "AdpcmPacket":
        raw = bytes(data)
        if len(raw) < PACKET_HEADER_SIZE:
            raise ValueError(
                f"ADPCM packet too short: {len(raw)} bytes (minimum {PACKET_HEADER_SIZE})"
            )
        seq, predictor, index, reserved = struct.unpack_from(PACKET_HEADER_FMT, raw, 0)
        if index > 88:
            index = 88
        return cls(
            seq=seq,
            predictor=predictor,
            index=index,
            reserved=reserved,
            payload=raw[PACKET_HEADER_SIZE:],
        )


def encode_nibble(sample: int, state: AdpcmState) -> int:
    """Encode one signed 16-bit PCM sample into a 4-bit IMA-ADPCM nibble, updating state."""
    step = STEP_TABLE[state.index]
    diff = int(sample) - state.predictor

    sign = 8 if diff < 0 else 0
    if sign:
        diff = -diff

    nibble = 0
    vpdiff = step >> 3

    if diff >= step:
        nibble |= 4
        diff -= step
        vpdiff += step
    step >>= 1
    if diff >= step:
        nibble |= 2
        diff -= step
        vpdiff += step
    step >>= 1
    if diff >= step:
        nibble |= 1
        vpdiff += step

    predictor = state.predictor - vpdiff if sign else state.predictor + vpdiff
    state.predictor = _clamp_int16(predictor)

    nibble |= sign
    state.index = _clamp_index(state.index + INDEX_TABLE[nibble])
    return nibble


def decode_nibble(nibble: int, state: AdpcmState) -> int:
    """Decode one 4-bit IMA-ADPCM nibble into a signed 16-bit PCM sample, updating state."""
    nibble &= 0x0F
    step = STEP_TABLE[state.index]

    vpdiff = step >> 3
    if nibble & 4:
        vpdiff += step
    if nibble & 2:
        vpdiff += step >> 1
    if nibble & 1:
        vpdiff += step >> 2

    predictor = state.predictor - vpdiff if (nibble & 8) else state.predictor + vpdiff
    state.predictor = _clamp_int16(predictor)
    state.index = _clamp_index(state.index + INDEX_TABLE[nibble])
    return state.predictor


def encode_samples(samples: Sequence[int] | array.array, state: AdpcmState) -> bytes:
    """Encode PCM int16 samples into IMA-ADPCM bytes (low nibble first, then high nibble).

    If ``len(samples)`` is odd, a trailing 0 sample is encoded into the high nibble of the last byte.
    """
    n = len(samples)
    out = bytearray((n + 1) // 2)
    step_table = STEP_TABLE
    index_table = INDEX_TABLE
    predictor = state.predictor
    index = state.index

    out_idx = 0
    i = 0
    while i < n:
        # Low nibble (sample i)
        step = step_table[index]
        diff = int(samples[i]) - predictor
        sign = 8 if diff < 0 else 0
        if sign:
            diff = -diff
        lo = 0
        vpdiff = step >> 3
        if diff >= step:
            lo |= 4
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            lo |= 2
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            lo |= 1
            vpdiff += step
        predictor = predictor - vpdiff if sign else predictor + vpdiff
        if predictor > 32767:
            predictor = 32767
        elif predictor < -32768:
            predictor = -32768
        lo |= sign
        index += index_table[lo]
        if index < 0:
            index = 0
        elif index > 88:
            index = 88

        # High nibble (sample i + 1, or 0 if odd tail)
        sample_hi = int(samples[i + 1]) if (i + 1) < n else 0
        step = step_table[index]
        diff = sample_hi - predictor
        sign = 8 if diff < 0 else 0
        if sign:
            diff = -diff
        hi = 0
        vpdiff = step >> 3
        if diff >= step:
            hi |= 4
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            hi |= 2
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            hi |= 1
            vpdiff += step
        predictor = predictor - vpdiff if sign else predictor + vpdiff
        if predictor > 32767:
            predictor = 32767
        elif predictor < -32768:
            predictor = -32768
        hi |= sign
        index += index_table[hi]
        if index < 0:
            index = 0
        elif index > 88:
            index = 88

        out[out_idx] = lo | (hi << 4)
        out_idx += 1
        i += 2

    state.predictor = predictor
    state.index = index
    return bytes(out)


def decode_bytes(adpcm_bytes: bytes | bytearray | memoryview, state: AdpcmState) -> array.array:
    """Decode IMA-ADPCM bytes (low nibble first, then high nibble) into array('h') samples."""
    step_table = STEP_TABLE
    index_table = INDEX_TABLE
    predictor = state.predictor
    index = state.index

    out = array.array("h", [0] * (len(adpcm_bytes) * 2))
    out_idx = 0

    for byte in adpcm_bytes:
        # Low nibble
        nibble = byte & 0x0F
        step = step_table[index]
        vpdiff = step >> 3
        if nibble & 4:
            vpdiff += step
        if nibble & 2:
            vpdiff += step >> 1
        if nibble & 1:
            vpdiff += step >> 2
        predictor = predictor - vpdiff if (nibble & 8) else predictor + vpdiff
        if predictor > 32767:
            predictor = 32767
        elif predictor < -32768:
            predictor = -32768
        index += index_table[nibble]
        if index < 0:
            index = 0
        elif index > 88:
            index = 88
        out[out_idx] = predictor
        out_idx += 1

        # High nibble
        nibble = (byte >> 4) & 0x0F
        step = step_table[index]
        vpdiff = step >> 3
        if nibble & 4:
            vpdiff += step
        if nibble & 2:
            vpdiff += step >> 1
        if nibble & 1:
            vpdiff += step >> 2
        predictor = predictor - vpdiff if (nibble & 8) else predictor + vpdiff
        if predictor > 32767:
            predictor = 32767
        elif predictor < -32768:
            predictor = -32768
        index += index_table[nibble]
        if index < 0:
            index = 0
        elif index > 88:
            index = 88
        out[out_idx] = predictor
        out_idx += 1

    state.predictor = predictor
    state.index = index
    return out


def encode_packet(
    samples: Sequence[int] | array.array,
    seq: int,
    state: AdpcmState | None = None,
) -> bytes:
    """Encode a slice of PCM int16 samples into one framed BLE ADPCM packet.

    The header stores ``(state.predictor, state.index)`` BEFORE nibble 0 of byte 0.
    ``state`` is updated in-place for continuous streaming across consecutive packets.
    """
    coder = state if state is not None else AdpcmState()
    init_predictor = coder.predictor
    init_index = coder.index
    payload = encode_samples(samples, coder)
    pkt = AdpcmPacket(
        seq=seq & 0xFFFF,
        predictor=init_predictor,
        index=init_index,
        reserved=0,
        payload=payload,
    )
    return pkt.to_bytes()


def decode_packet(
    packet_bytes: bytes | bytearray | memoryview,
) -> tuple[int, array.array]:
    """Decode one framed BLE ADPCM packet into ``(seq, pcm_samples_array)``."""
    pkt = AdpcmPacket.from_bytes(packet_bytes)
    state = AdpcmState(predictor=pkt.predictor, index=pkt.index)
    samples = decode_bytes(pkt.payload, state)
    return pkt.seq, samples


def decode_packet_to_pcm_bytes(
    packet_bytes: bytes | bytearray | memoryview,
) -> tuple[int, bytes]:
    """Decode one framed BLE ADPCM packet into ``(seq, int16_le_pcm_bytes)``."""
    seq, samples = decode_packet(packet_bytes)
    return seq, samples_to_pcm_bytes(samples)


def encode_pcm_stream(
    pcm_bytes: bytes | bytearray | memoryview,
    samples_per_packet: int = DEFAULT_SAMPLES_PER_PACKET,
    start_seq: int = 0,
    state: AdpcmState | None = None,
) -> list[bytes]:
    """Chunk little-endian int16 PCM bytes into framed BLE ADPCM packets.

    Each packet carries up to ``samples_per_packet`` samples (default 400 = 200 ADPCM bytes = 25ms).
    """
    if samples_per_packet <= 0 or samples_per_packet % 2 != 0:
        raise ValueError("samples_per_packet must be a positive even integer")
    samples = pcm_bytes_to_samples(pcm_bytes)
    coder = state if state is not None else AdpcmState()
    packets: list[bytes] = []
    seq = start_seq & 0xFFFF
    for offset in range(0, len(samples), samples_per_packet):
        chunk = samples[offset : offset + samples_per_packet]
        packets.append(encode_packet(chunk, seq=seq, state=coder))
        seq = (seq + 1) & 0xFFFF
    return packets


def decode_pcm_stream(packets: Iterable[bytes | bytearray | memoryview]) -> bytes:
    """Decode a sequence of framed BLE ADPCM packets into concatenated int16_le PCM bytes."""
    chunks: list[bytes] = []
    for pkt in packets:
        _, pcm = decode_packet_to_pcm_bytes(pkt)
        chunks.append(pcm)
    return b"".join(chunks)
