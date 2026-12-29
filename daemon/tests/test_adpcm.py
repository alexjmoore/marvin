"""Unit tests for Intel/DVI IMA-ADPCM codec and BLE audio packet framing."""

from __future__ import annotations

import array
import math
import struct
import unittest

from marvin_daemon.adpcm import (
    DEFAULT_ADPCM_PAYLOAD_BYTES,
    DEFAULT_SAMPLES_PER_PACKET,
    INDEX_TABLE,
    PACKET_HEADER_FMT,
    PACKET_HEADER_SIZE,
    STEP_TABLE,
    AdpcmPacket,
    AdpcmState,
    decode_bytes,
    decode_nibble,
    decode_packet,
    decode_pcm_stream,
    encode_nibble,
    encode_packet,
    encode_pcm_stream,
    encode_samples,
    pcm_bytes_to_samples,
    samples_to_pcm_bytes,
)


def _snr_db(original: list[int], reconstructed: list[int]) -> float:
    signal_power = sum(float(x) * float(x) for x in original)
    noise_power = sum(float(a - b) ** 2 for a, b in zip(original, reconstructed))
    if noise_power == 0.0:
        return 100.0
    return 10.0 * math.log10(signal_power / noise_power)


class TestAdpcmCodec(unittest.TestCase):
    def test_tables_match_ima_dvi_standard(self) -> None:
        self.assertEqual(len(INDEX_TABLE), 16)
        self.assertEqual(len(STEP_TABLE), 89)
        self.assertEqual(STEP_TABLE[0], 7)
        self.assertEqual(STEP_TABLE[88], 32767)
        self.assertEqual(PACKET_HEADER_SIZE, 6)

    def test_nibble_order_low_then_high(self) -> None:
        # Encode two known samples and check byte 0 packing: low nibble = sample 0, high = sample 1
        samples = [1000, -1000]
        s_ref = AdpcmState(predictor=0, index=10)
        n0 = encode_nibble(samples[0], s_ref)
        n1 = encode_nibble(samples[1], s_ref)

        s_enc = AdpcmState(predictor=0, index=10)
        encoded = encode_samples(samples, s_enc)
        self.assertEqual(len(encoded), 1)
        self.assertEqual(encoded[0], (n0 & 0x0F) | ((n1 & 0x0F) << 4))
        self.assertEqual(s_enc, s_ref)

        # Decode with same initial state and verify bit-exact predictor match
        s_dec = AdpcmState(predictor=0, index=10)
        d0 = decode_nibble(n0, s_dec)
        d1 = decode_nibble(n1, s_dec)
        s_dec2 = AdpcmState(predictor=0, index=10)
        decoded = decode_bytes(encoded, s_dec2)
        self.assertEqual(list(decoded), [d0, d1])
        self.assertEqual(s_dec2, s_ref)

    def test_packet_header_captures_state_before_nibble_zero(self) -> None:
        state = AdpcmState(predictor=1234, index=25)
        samples = [1500, 1800, 2100, 1900]
        pkt_bytes = encode_packet(samples, seq=42, state=state)

        seq, pred, idx, reserved = struct.unpack_from(PACKET_HEADER_FMT, pkt_bytes, 0)
        self.assertEqual(seq, 42)
        self.assertEqual(pred, 1234)
        self.assertEqual(idx, 25)
        self.assertEqual(reserved, 0)
        self.assertEqual(len(pkt_bytes), PACKET_HEADER_SIZE + 2)

        # State should have advanced after encoding
        self.assertNotEqual((state.predictor, state.index), (1234, 25))

        # Decoding packet standalone recovers exact decoded samples
        dec_seq, dec_samples = decode_packet(pkt_bytes)
        self.assertEqual(dec_seq, 42)
        self.assertEqual(len(dec_samples), 4)

        # Verify bit-for-bit equality against manual nibble decode from header state
        manual_state = AdpcmState(predictor=1234, index=25)
        manual_out = decode_bytes(pkt_bytes[PACKET_HEADER_SIZE:], manual_state)
        self.assertEqual(list(dec_samples), list(manual_out))
        self.assertEqual(manual_state, state)

    def test_sine_wave_stream_roundtrip_high_snr(self) -> None:
        # 0.25 seconds of 440Hz sine at 16kHz -> 4000 samples -> 10 packets of 200 ADPCM bytes
        sr = 16000
        num_samples = DEFAULT_SAMPLES_PER_PACKET * 10
        original = [
            int(round(18000.0 * math.sin(2.0 * math.pi * 440.0 * i / sr)))
            for i in range(num_samples)
        ]
        pcm_in = samples_to_pcm_bytes(original)

        packets = encode_pcm_stream(pcm_in, samples_per_packet=DEFAULT_SAMPLES_PER_PACKET)
        self.assertEqual(len(packets), 10)
        for idx, pkt in enumerate(packets):
            self.assertEqual(len(pkt), PACKET_HEADER_SIZE + DEFAULT_ADPCM_PAYLOAD_BYTES)
            parsed = AdpcmPacket.from_bytes(pkt)
            self.assertEqual(parsed.seq, idx)

        pcm_out = decode_pcm_stream(packets)
        reconstructed = list(pcm_bytes_to_samples(pcm_out))
        self.assertEqual(len(reconstructed), len(original))

        snr_full = _snr_db(original, reconstructed)
        snr_steady = _snr_db(original[40:], reconstructed[40:])
        self.assertGreater(snr_full, 25.0, f"Expected full IMA-ADPCM sine SNR > 25dB, got {snr_full:.2f}dB")
        self.assertGreater(
            snr_steady, 33.0, f"Expected steady-state IMA-ADPCM sine SNR > 33dB, got {snr_steady:.2f}dB"
        )

        # Packet-loss resilience: decoding packet #5 directly without packets 0..4 works identically
        seq5, pkt5_samples = decode_packet(packets[5])
        self.assertEqual(seq5, 5)
        start = 5 * DEFAULT_SAMPLES_PER_PACKET
        end = start + DEFAULT_SAMPLES_PER_PACKET
        self.assertEqual(list(pkt5_samples), reconstructed[start:end])

    def test_seq_wraparound_and_clamping(self) -> None:
        extremes = [-32768, 32767, -32768, 32767, 0, 0]
        pcm = samples_to_pcm_bytes(extremes)
        packets = encode_pcm_stream(pcm, samples_per_packet=2, start_seq=65535)
        seqs = [AdpcmPacket.from_bytes(p).seq for p in packets]
        self.assertEqual(seqs, [65535, 0, 1])

        decoded = pcm_bytes_to_samples(decode_pcm_stream(packets))
        for s in decoded:
            self.assertGreaterEqual(s, -32768)
            self.assertLessEqual(s, 32767)

    def test_odd_sample_count_and_short_packet_error(self) -> None:
        state = AdpcmState()
        encoded = encode_samples([500, 700, 900], state)
        self.assertEqual(len(encoded), 2)
        with self.assertRaises(ValueError):
            AdpcmPacket.from_bytes(b"\x00\x01\x02")


if __name__ == "__main__":
    unittest.main()
