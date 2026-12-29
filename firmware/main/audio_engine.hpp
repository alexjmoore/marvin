#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>

#include "adpcm.hpp"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "protocol.hpp"

namespace marvin {

enum class AudioMode : uint8_t {
  Idle,
  Recording,
  Playing,
};

struct AudioEvent {
  enum class Type : uint8_t {
    None,
    RecordingFinished,
    PlaybackStarted,
    PlaybackFinished,
  };

  Type type = Type::None;
  std::string stream_id;
  std::string reason;  // "vad_silence", "user_stop", "max_duration", "cancelled"
  bool cancelled = false;
};

// Strict half-duplex CoreS3 / M5StickS3 Audio Engine (Mic & Speaker share I2S).
// Guarantees M5.Speaker.end() before M5.Mic.begin() and M5.Mic.end() before
// M5.Speaker.begin() via a single owning audio task + mutex.
class AudioEngine {
 public:
  using AudioPacketCallback = std::function<void(const uint8_t* data, size_t len)>;
  using MaxPayloadGetter = std::function<size_t()>;
  using ActivityCallback = std::function<void(bool active)>;

  static constexpr uint32_t kDefaultSampleRate = proto::kAudioSampleRateHz;
  static constexpr uint32_t kVadSilenceStopMs = 1200;
  static constexpr uint32_t kNoSpeechTimeoutMs = 5500;
  static constexpr uint32_t kMaxRecordDurationMs = 30000;
  static constexpr uint32_t kPlaybackIdleTimeoutMs = 2500;

  // Jitter buffer & coalescing parameters for artifact-free BLE TTS playback.
  // Matches host daemon's 7-packet (175ms) initial burst cleanly!
  static constexpr size_t kPrebufferPackets = 6;         // ~150ms @ 25ms/pkt
  static constexpr uint32_t kPrebufferMaxWaitMs = 420;  // cap startup latency
  static constexpr size_t kCoalesceTargetSamples = 1600; // 4 pkts = 100ms DMA chunk
  static constexpr size_t kPcmRingSlots = 4;
  static constexpr size_t kPcmRingSlotSamples = 2048;

  AudioEngine() = default;
  ~AudioEngine() = default;

  AudioEngine(const AudioEngine&) = delete;
  AudioEngine& operator=(const AudioEngine&) = delete;

  bool init(AudioPacketCallback on_packet, MaxPayloadGetter get_max_payload,
            ActivityCallback on_activity = nullptr);

  // Tap-to-Talk controls (non-blocking; executed strictly on audio_task).
  bool startRecording(const std::string& stream_id);
  void stopRecording(const char* reason = "user_stop");
  void cancelRecording();

  // TTS playback controls (non-blocking; safe from main loop or BLE callback).
  void startPlayback(const std::string& stream_id,
                     uint32_t sample_rate = kDefaultSampleRate);
  void pushPlaybackPacket(const uint8_t* data, size_t len);
  void endPlayback(const std::string& stream_id);
  void stopPlayback();

  // Mute, volume & VAD controls (default vol 152 avoids micro-speaker clipping).
  void setMuted(bool muted);
  bool isMuted() const { return muted_.load(); }
  void setVolume(uint8_t volume);
  uint8_t volume() const { return volume_.load(); }
  void setVadSilenceMs(uint32_t ms);
  uint32_t vadSilenceMs() const { return vad_silence_ms_.load(); }

  AudioMode mode() const { return mode_.load(); }
  bool isRecording() const { return mode_.load() == AudioMode::Recording; }
  bool isPlaying() const { return mode_.load() == AudioMode::Playing; }
  bool isActive() const { return mode_.load() != AudioMode::Idle; }
  float audioLevel() const { return audio_level_.load(); }

  // Pops completion/state events for app_main to process on the main loop.
  bool popEvent(AudioEvent& out_event);

 private:
  struct PlaybackPacket {
    uint16_t len;
    uint8_t data[256];
  };

  enum class CommandType : uint8_t {
    None,
    StartRecord,
    StopRecord,
    CancelRecord,
    StartPlay,
    EndPlay,
    StopPlay,
  };

  struct Command {
    CommandType type = CommandType::None;
    char stream_id[48] = {};
    char reason[24] = {};
    uint32_t sample_rate = kDefaultSampleRate;
  };

  static void audioTaskEntry(void* arg);
  void taskLoop();

  // STRICT HALF-DUPLEX HARDWARE TRANSITIONS (called ONLY from audio_task
  // while holding hw_mutex_).
  bool enterMicModeLocked();
  bool enterSpeakerModeLocked(uint32_t sample_rate);
  void enterIdleModeLocked();

  void runRecordingSession(const std::string& stream_id);
  void runPlaybackSession(const std::string& stream_id, uint32_t sample_rate);

  void pushEvent(AudioEvent ev);
  void notifyActivity(bool active);
  static float computeRms(const int16_t* samples, size_t count);
  static void applyFadeIn(int16_t* samples, size_t count, size_t fade_samples);
  static void applyFadeOut(int16_t* samples, size_t count, size_t fade_samples);
  void updateAudioLevel(float rms);

  SemaphoreHandle_t hw_mutex_ = nullptr;
  SemaphoreHandle_t event_mutex_ = nullptr;
  QueueHandle_t cmd_queue_ = nullptr;
  QueueHandle_t playback_queue_ = nullptr;
  TaskHandle_t task_handle_ = nullptr;

  AudioPacketCallback on_packet_;
  MaxPayloadGetter get_max_payload_;
  ActivityCallback on_activity_;

  std::atomic<AudioMode> mode_{AudioMode::Idle};
  std::atomic<float> audio_level_{0.0f};
  std::atomic<bool> muted_{false};
  std::atomic<uint8_t> volume_{152};
  std::atomic<uint32_t> vad_silence_ms_{kVadSilenceStopMs};
  std::atomic<bool> playback_end_flag_{false};

  static constexpr size_t kEventQueueCap = 12;
  AudioEvent event_ring_[kEventQueueCap]{};
  size_t event_head_ = 0;
  size_t event_tail_ = 0;
  size_t event_count_ = 0;

  // 4-slot coalesced ping-pong DMA buffers (4 x 2048 int16 = 16 KB in BSS).
  // M5.Speaker holds at most 2 buffers in flight (playing + 1 queued), so a
  // 4-slot ring guarantees a slot is never overwritten while DMA reads it.
  int16_t spk_pcm_ring_[kPcmRingSlots][kPcmRingSlotSamples]{};
};

}  // namespace marvin
