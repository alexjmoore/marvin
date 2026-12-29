#pragma once

#include <cstddef>
#include <cstdint>

namespace marvin::adpcm {

// Standard Intel/DVI IMA-ADPCM tables (16kHz mono).
inline constexpr int8_t kIndexTable[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
};

inline constexpr int16_t kStepTable[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,
    19,    21,    23,    25,    28,    31,    34,    37,    41,    45,
    50,    55,    60,    66,    73,    80,    88,    97,    107,   118,
    130,   143,   157,   173,   190,   209,   230,   253,   279,   307,
    337,   371,   408,   449,   494,   544,   598,   658,   724,   796,
    876,   963,   1060,  1166,  1282,  1411,  1552,  1707,  1878,  2066,
    2272,  2499,  2749,  3024,  3327,  3660,  4026,  4428,  4871,  5358,
    5894,  6484,  7132,  7845,  8630,  9493,  10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

// Audio packet wire format (<HhBB):
//   [0..1] uint16_le seq
//   [2..3] int16_le  predictor (state BEFORE encoding/decoding nibble 0)
//   [4]    uint8     index     (0..88, state BEFORE nibble 0)
//   [5]    uint8     reserved  (0)
//   [6..]  N ADPCM bytes (low nibble first = sample 2*i, high nibble = sample 2*i+1)
inline constexpr size_t kPacketHeaderSize = 6;
inline constexpr size_t kDefaultAdpcmBytes = 200;  // 400 samples = 25ms @ 16kHz
inline constexpr size_t kDefaultPcmSamples = kDefaultAdpcmBytes * 2;
inline constexpr size_t kDefaultPacketSize = kPacketHeaderSize + kDefaultAdpcmBytes;

struct State {
  int16_t predictor = 0;
  uint8_t index = 0;

  void reset(int16_t pred = 0, uint8_t idx = 0) {
    predictor = pred;
    index = (idx > 88) ? 88 : idx;
  }
};

struct PacketHeader {
  uint16_t seq = 0;
  int16_t predictor = 0;
  uint8_t index = 0;
  uint8_t reserved = 0;
};

inline void writeHeader(uint8_t* dst, const PacketHeader& hdr) {
  dst[0] = static_cast<uint8_t>(hdr.seq & 0xFFu);
  dst[1] = static_cast<uint8_t>((hdr.seq >> 8) & 0xFFu);
  const uint16_t pred_u = static_cast<uint16_t>(hdr.predictor);
  dst[2] = static_cast<uint8_t>(pred_u & 0xFFu);
  dst[3] = static_cast<uint8_t>((pred_u >> 8) & 0xFFu);
  dst[4] = (hdr.index > 88) ? 88 : hdr.index;
  dst[5] = hdr.reserved;
}

inline bool readHeader(const uint8_t* src, size_t len, PacketHeader& hdr) {
  if (src == nullptr || len < kPacketHeaderSize) {
    return false;
  }
  hdr.seq = static_cast<uint16_t>(src[0]) |
            (static_cast<uint16_t>(src[1]) << 8);
  const uint16_t pred_u = static_cast<uint16_t>(src[2]) |
                          (static_cast<uint16_t>(src[3]) << 8);
  hdr.predictor = static_cast<int16_t>(pred_u);
  hdr.index = (src[4] > 88) ? 88 : src[4];
  hdr.reserved = src[5];
  return true;
}

class Encoder {
 public:
  void reset(int16_t predictor = 0, uint8_t index = 0) {
    state_.reset(predictor, index);
  }

  State state() const { return state_; }

  uint8_t encodeSample(int16_t sample) {
    int step = kStepTable[state_.index];
    int diff = static_cast<int>(sample) - static_cast<int>(state_.predictor);
    uint8_t nibble = 0;
    if (diff < 0) {
      nibble = 8;
      diff = -diff;
    }

    int vpdiff = step >> 3;
    if (diff >= step) {
      nibble |= 4;
      diff -= step;
      vpdiff += step;
    }
    step >>= 1;
    if (diff >= step) {
      nibble |= 2;
      diff -= step;
      vpdiff += step;
    }
    step >>= 1;
    if (diff >= step) {
      nibble |= 1;
      vpdiff += step;
    }

    int pred = static_cast<int>(state_.predictor);
    if (nibble & 8) {
      pred -= vpdiff;
    } else {
      pred += vpdiff;
    }
    if (pred > 32767) {
      pred = 32767;
    } else if (pred < -32768) {
      pred = -32768;
    }
    state_.predictor = static_cast<int16_t>(pred);

    int idx = static_cast<int>(state_.index) + kIndexTable[nibble & 0x0Fu];
    if (idx < 0) {
      idx = 0;
    } else if (idx > 88) {
      idx = 88;
    }
    state_.index = static_cast<uint8_t>(idx);

    return static_cast<uint8_t>(nibble & 0x0Fu);
  }

  // Encodes `sample_count` (must be even; trailing odd sample is ignored) PCM
  // samples into `sample_count / 2` ADPCM bytes (low nibble first, then high).
  // Returns number of ADPCM bytes written.
  size_t encode(const int16_t* pcm, size_t sample_count, uint8_t* out_adpcm) {
    const size_t pairs = sample_count / 2;
    for (size_t i = 0; i < pairs; ++i) {
      const uint8_t lo = encodeSample(pcm[i * 2]);
      const uint8_t hi = encodeSample(pcm[i * 2 + 1]);
      out_adpcm[i] = static_cast<uint8_t>((lo & 0x0Fu) | ((hi & 0x0Fu) << 4));
    }
    return pairs;
  }

  // Encodes PCM samples into a complete framed BLE audio packet:
  // 6-byte header (capturing predictor & index BEFORE nibble 0) + ADPCM payload.
  // Returns total packet size in bytes (0 if out_capacity is insufficient).
  size_t encodePacket(uint16_t seq, const int16_t* pcm, size_t sample_count,
                      uint8_t* out_packet, size_t out_capacity) {
    const size_t adpcm_bytes = sample_count / 2;
    const size_t total_bytes = kPacketHeaderSize + adpcm_bytes;
    if (pcm == nullptr || out_packet == nullptr || out_capacity < total_bytes) {
      return 0;
    }

    PacketHeader hdr;
    hdr.seq = seq;
    hdr.predictor = state_.predictor;
    hdr.index = state_.index;
    hdr.reserved = 0;
    writeHeader(out_packet, hdr);

    encode(pcm, adpcm_bytes * 2, out_packet + kPacketHeaderSize);
    return total_bytes;
  }

 private:
  State state_{};
};

class Decoder {
 public:
  void reset(int16_t predictor = 0, uint8_t index = 0) {
    state_.reset(predictor, index);
  }

  State state() const { return state_; }

  int16_t decodeNibble(uint8_t nibble) {
    nibble &= 0x0Fu;
    const int step = kStepTable[state_.index];
    int vpdiff = step >> 3;
    if (nibble & 4) vpdiff += step;
    if (nibble & 2) vpdiff += (step >> 1);
    if (nibble & 1) vpdiff += (step >> 2);

    int pred = static_cast<int>(state_.predictor);
    if (nibble & 8) {
      pred -= vpdiff;
    } else {
      pred += vpdiff;
    }
    if (pred > 32767) {
      pred = 32767;
    } else if (pred < -32768) {
      pred = -32768;
    }
    state_.predictor = static_cast<int16_t>(pred);

    int idx = static_cast<int>(state_.index) + kIndexTable[nibble];
    if (idx < 0) {
      idx = 0;
    } else if (idx > 88) {
      idx = 88;
    }
    state_.index = static_cast<uint8_t>(idx);

    return state_.predictor;
  }

  // Decodes `adpcm_bytes` into `adpcm_bytes * 2` int16 PCM samples.
  // Returns number of PCM samples written.
  size_t decode(const uint8_t* adpcm, size_t adpcm_bytes, int16_t* out_pcm) {
    for (size_t i = 0; i < adpcm_bytes; ++i) {
      const uint8_t byte = adpcm[i];
      out_pcm[i * 2] = decodeNibble(byte & 0x0Fu);
      out_pcm[i * 2 + 1] = decodeNibble((byte >> 4) & 0x0Fu);
    }
    return adpcm_bytes * 2;
  }

  // Decodes a complete framed BLE audio packet, synchronizing state from the
  // 6-byte header BEFORE decoding nibble 0 so packet loss self-heals cleanly.
  // Returns number of PCM samples written (0 on error).
  size_t decodePacket(const uint8_t* packet, size_t packet_len,
                      int16_t* out_pcm, size_t max_samples,
                      PacketHeader* out_header = nullptr) {
    PacketHeader hdr;
    if (!readHeader(packet, packet_len, hdr)) {
      return 0;
    }
    if (out_header != nullptr) {
      *out_header = hdr;
    }

    const size_t adpcm_bytes = packet_len - kPacketHeaderSize;
    const size_t needed_samples = adpcm_bytes * 2;
    if (out_pcm == nullptr || max_samples < needed_samples) {
      return 0;
    }

    reset(hdr.predictor, hdr.index);
    return decode(packet + kPacketHeaderSize, adpcm_bytes, out_pcm);
  }

 private:
  State state_{};
};

}  // namespace marvin::adpcm
