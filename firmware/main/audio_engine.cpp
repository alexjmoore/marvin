#include "audio_engine.hpp"

#include <M5Unified.h>
#include <algorithm>
#include <cmath>
#include <cstring>

#include "esp_log.h"
#include "esp_timer.h"

namespace marvin {

namespace {

constexpr const char* kTag = "marvin_audio";
constexpr size_t kPlaybackQueueDepth = 48;     // ~1.2s jitter cushion @ 25ms/pkt
constexpr size_t kCmdQueueDepth = 8;
constexpr size_t kMaxSamplesPerCapture = 400;  // 25ms @ 16kHz
constexpr size_t kFadeSamples = 80;            // 5ms click-free fade @ 16kHz

uint32_t nowMs() {
  return static_cast<uint32_t>(esp_timer_get_time() / 1000ULL);
}

void copyStr(char* dst, size_t dst_cap, const char* src) {
  if (dst_cap == 0) return;
  if (src == nullptr) {
    dst[0] = '\0';
    return;
  }
  std::strncpy(dst, src, dst_cap - 1);
  dst[dst_cap - 1] = '\0';
}

}  // namespace

bool AudioEngine::init(AudioPacketCallback on_packet,
                       MaxPayloadGetter get_max_payload,
                       ActivityCallback on_activity) {
  on_packet_ = std::move(on_packet);
  get_max_payload_ = std::move(get_max_payload);
  on_activity_ = std::move(on_activity);

  hw_mutex_ = xSemaphoreCreateMutex();
  event_mutex_ = xSemaphoreCreateMutex();
  cmd_queue_ = xQueueCreate(kCmdQueueDepth, sizeof(Command));
  playback_queue_ = xQueueCreate(kPlaybackQueueDepth, sizeof(PlaybackPacket));

  if (hw_mutex_ == nullptr || event_mutex_ == nullptr ||
      cmd_queue_ == nullptr || playback_queue_ == nullptr) {
    ESP_LOGE(kTag, "Failed to allocate AudioEngine RTOS primitives");
    return false;
  }

  // Ensure both peripherals start fully off for half-duplex safety & low power.
  if (xSemaphoreTake(hw_mutex_, portMAX_DELAY) == pdTRUE) {
    enterIdleModeLocked();
    xSemaphoreGive(hw_mutex_);
  }

  BaseType_t ok = xTaskCreatePinnedToCore(
      audioTaskEntry, "marvin_audio", 8192, this, 4, &task_handle_, 1);
  if (ok != pdPASS) {
    ESP_LOGE(kTag, "Failed to create audio task");
    return false;
  }

  ESP_LOGI(kTag, "Half-duplex AudioEngine initialized (16kHz IMA-ADPCM + VAD, vol=%u)",
           static_cast<unsigned>(volume_.load()));
  return true;
}

bool AudioEngine::startRecording(const std::string& stream_id) {
  if (cmd_queue_ == nullptr) return false;
  Command cmd{};
  cmd.type = CommandType::StartRecord;
  copyStr(cmd.stream_id, sizeof(cmd.stream_id), stream_id.c_str());
  return xQueueSend(cmd_queue_, &cmd, pdMS_TO_TICKS(10)) == pdTRUE;
}

void AudioEngine::stopRecording(const char* reason) {
  if (cmd_queue_ == nullptr) return;
  Command cmd{};
  cmd.type = CommandType::StopRecord;
  copyStr(cmd.reason, sizeof(cmd.reason),
          reason != nullptr ? reason : "user_stop");
  xQueueSend(cmd_queue_, &cmd, pdMS_TO_TICKS(10));
}

void AudioEngine::cancelRecording() {
  if (cmd_queue_ == nullptr) return;
  Command cmd{};
  cmd.type = CommandType::CancelRecord;
  copyStr(cmd.reason, sizeof(cmd.reason), "cancelled");
  xQueueSend(cmd_queue_, &cmd, pdMS_TO_TICKS(10));
}

void AudioEngine::startPlayback(const std::string& stream_id,
                                uint32_t sample_rate) {
  if (cmd_queue_ == nullptr) return;
  playback_end_flag_.store(false);
  xQueueReset(playback_queue_);

  Command cmd{};
  cmd.type = CommandType::StartPlay;
  copyStr(cmd.stream_id, sizeof(cmd.stream_id), stream_id.c_str());
  cmd.sample_rate = (sample_rate >= 8000 && sample_rate <= 48000)
                        ? sample_rate
                        : kDefaultSampleRate;
  xQueueSend(cmd_queue_, &cmd, pdMS_TO_TICKS(10));
}

void AudioEngine::pushPlaybackPacket(const uint8_t* data, size_t len) {
  if (playback_queue_ == nullptr || data == nullptr ||
      len < adpcm::kPacketHeaderSize || len > sizeof(PlaybackPacket::data)) {
    return;
  }

  PlaybackPacket pkt{};
  pkt.len = static_cast<uint16_t>(len);
  std::memcpy(pkt.data, data, len);

  // Drop oldest packet only if the 1.2s jitter queue is completely saturated.
  if (xQueueSend(playback_queue_, &pkt, 0) != pdTRUE) {
    PlaybackPacket dropped{};
    xQueueReceive(playback_queue_, &dropped, 0);
    xQueueSend(playback_queue_, &pkt, 0);
  }

  // Auto-start playback if packets arrive before audio_start was processed.
  if (mode_.load() == AudioMode::Idle) {
    Command cmd{};
    cmd.type = CommandType::StartPlay;
    cmd.sample_rate = kDefaultSampleRate;
    xQueueSend(cmd_queue_, &cmd, 0);
  }
}

void AudioEngine::endPlayback(const std::string& stream_id) {
  playback_end_flag_.store(true);
  if (cmd_queue_ == nullptr) return;
  Command cmd{};
  cmd.type = CommandType::EndPlay;
  copyStr(cmd.stream_id, sizeof(cmd.stream_id), stream_id.c_str());
  xQueueSend(cmd_queue_, &cmd, 0);
}

void AudioEngine::stopPlayback() {
  playback_end_flag_.store(true);
  if (playback_queue_ != nullptr) {
    xQueueReset(playback_queue_);
  }
  if (cmd_queue_ == nullptr) return;
  Command cmd{};
  cmd.type = CommandType::StopPlay;
  xQueueSend(cmd_queue_, &cmd, pdMS_TO_TICKS(10));
}

void AudioEngine::setMuted(bool muted) {
  muted_.store(muted);
  if (hw_mutex_ != nullptr && xSemaphoreTake(hw_mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
    if (mode_.load() == AudioMode::Playing && M5.Speaker.isEnabled()) {
      M5.Speaker.setVolume(muted ? 0 : volume_.load());
    }
    xSemaphoreGive(hw_mutex_);
  }
}

void AudioEngine::setVolume(uint8_t volume) {
  volume_.store(volume);
  if (hw_mutex_ != nullptr && xSemaphoreTake(hw_mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
    if (mode_.load() == AudioMode::Playing && M5.Speaker.isEnabled()) {
      M5.Speaker.setVolume(muted_.load() ? 0 : volume);
    }
    xSemaphoreGive(hw_mutex_);
  }
}

void AudioEngine::setVadSilenceMs(uint32_t ms) {
  vad_silence_ms_.store(std::clamp<uint32_t>(ms, 500u, 4000u));
}

bool AudioEngine::popEvent(AudioEvent& out_event) {
  bool found = false;
  if (event_mutex_ != nullptr &&
      xSemaphoreTake(event_mutex_, pdMS_TO_TICKS(10)) == pdTRUE) {
    if (event_count_ > 0) {
      out_event = std::move(event_ring_[event_tail_]);
      event_tail_ = (event_tail_ + 1) % kEventQueueCap;
      --event_count_;
      found = true;
    }
    xSemaphoreGive(event_mutex_);
  }
  return found;
}

void AudioEngine::pushEvent(AudioEvent ev) {
  if (event_mutex_ != nullptr &&
      xSemaphoreTake(event_mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
    if (event_count_ == kEventQueueCap) {
      event_tail_ = (event_tail_ + 1) % kEventQueueCap;
      --event_count_;
    }
    event_ring_[event_head_] = std::move(ev);
    event_head_ = (event_head_ + 1) % kEventQueueCap;
    ++event_count_;
    xSemaphoreGive(event_mutex_);
  }
}

void AudioEngine::notifyActivity(bool active) {
  if (on_activity_) {
    on_activity_(active);
  }
}

float AudioEngine::computeRms(const int16_t* samples, size_t count) {
  if (samples == nullptr || count == 0) {
    return 0.0f;
  }
  double sum_sq = 0.0;
  for (size_t i = 0; i < count; ++i) {
    const double s = static_cast<double>(samples[i]);
    sum_sq += s * s;
  }
  return static_cast<float>(std::sqrt(sum_sq / static_cast<double>(count)));
}

void AudioEngine::applyFadeIn(int16_t* samples, size_t count,
                              size_t fade_samples) {
  const size_t n = std::min(count, fade_samples);
  for (size_t i = 0; i < n; ++i) {
    const int32_t scaled =
        (static_cast<int32_t>(samples[i]) * static_cast<int32_t>(i)) /
        static_cast<int32_t>(n);
    samples[i] = static_cast<int16_t>(scaled);
  }
}

void AudioEngine::applyFadeOut(int16_t* samples, size_t count,
                               size_t fade_samples) {
  const size_t n = std::min(count, fade_samples);
  const size_t start = count - n;
  for (size_t i = 0; i < n; ++i) {
    const int32_t rem = static_cast<int32_t>(n - 1 - i);
    const int32_t scaled =
        (static_cast<int32_t>(samples[start + i]) * rem) /
        static_cast<int32_t>(n);
    samples[start + i] = static_cast<int16_t>(scaled);
  }
}

void AudioEngine::updateAudioLevel(float rms) {
  const float raw = std::clamp(rms / 6500.0f, 0.0f, 1.0f);
  const float prev = audio_level_.load();
  const float alpha = (raw > prev) ? 0.55f : 0.25f;
  audio_level_.store(prev + (raw - prev) * alpha);
}

// ============================================================================
// STRICT HALF-DUPLEX HARDWARE TRANSITIONS (Mic <-> Speaker)
// ============================================================================

bool AudioEngine::enterMicModeLocked() {
  // MANDATORY rule: ALWAYS end Speaker before beginning Mic!
  if (M5.Speaker.isEnabled()) {
    M5.Speaker.stop();
    M5.Speaker.end();
  }
  // Brief settle delay lets shared ES8311/AW88298 codec + I2S pins cleanly
  // release after speaker playback (crucial for cue -> auto_record flow).
  vTaskDelay(pdMS_TO_TICKS(15));

  auto mic_cfg = M5.Mic.config();
  mic_cfg.sample_rate = kDefaultSampleRate;
  mic_cfg.stereo = false;
  mic_cfg.dma_buf_count = 8;
  mic_cfg.dma_buf_len = 256;
  mic_cfg.task_priority = 5;
  mic_cfg.task_pinned_core = 1;
  M5.Mic.config(mic_cfg);

  if (!M5.Mic.begin()) {
    ESP_LOGE(kTag, "M5.Mic.begin() failed");
    mode_.store(AudioMode::Idle);
    return false;
  }

  mode_.store(AudioMode::Recording);
  ESP_LOGI(kTag, "Audio hardware -> MIC (16kHz mono, dma=%ux%u)",
           static_cast<unsigned>(mic_cfg.dma_buf_count),
           static_cast<unsigned>(mic_cfg.dma_buf_len));
  return true;
}

bool AudioEngine::enterSpeakerModeLocked(uint32_t sample_rate) {
  // MANDATORY rule: ALWAYS end Mic before beginning Speaker!
  if (M5.Mic.isEnabled()) {
    M5.Mic.end();
    vTaskDelay(pdMS_TO_TICKS(15));
  }

  auto spk_cfg = M5.Speaker.config();
  // On M5StickS3 (ES8311), preserve M5Unified's native stereo/22050Hz hardware
  // I2S config (M5.Speaker.playRaw resamples our 16kHz mono PCM smoothly).
  // On CoreS3 (AW88298), run directly at the incoming stream sample rate.
  if (M5.getBoard() != m5::board_t::board_M5StickS3) {
    spk_cfg.sample_rate = sample_rate;
    spk_cfg.stereo = false;
  }
  // Generous DMA buffers & priority above UI render so SPI LCD never starves I2S.
  spk_cfg.dma_buf_count = 10;
  spk_cfg.dma_buf_len = 512;
  spk_cfg.task_priority = 5;
  spk_cfg.task_pinned_core = 1;
  M5.Speaker.config(spk_cfg);

  if (!M5.Speaker.begin()) {
    ESP_LOGE(kTag, "M5.Speaker.begin() failed");
    mode_.store(AudioMode::Idle);
    return false;
  }

  M5.Speaker.setVolume(muted_.load() ? 0 : volume_.load());
  mode_.store(AudioMode::Playing);
  ESP_LOGI(kTag,
           "Audio hardware -> SPEAKER (in=%uHz, hw=%uHz, stereo=%d, dma=%ux%u, vol=%u)",
           static_cast<unsigned>(sample_rate),
           static_cast<unsigned>(spk_cfg.sample_rate),
           spk_cfg.stereo ? 1 : 0,
           static_cast<unsigned>(spk_cfg.dma_buf_count),
           static_cast<unsigned>(spk_cfg.dma_buf_len),
           muted_.load() ? 0u : static_cast<unsigned>(volume_.load()));
  return true;
}

void AudioEngine::enterIdleModeLocked() {
  if (M5.Mic.isEnabled()) {
    M5.Mic.end();
  }
  if (M5.Speaker.isEnabled()) {
    M5.Speaker.stop();
    M5.Speaker.end();
  }
  mode_.store(AudioMode::Idle);
  audio_level_.store(0.0f);
  ESP_LOGD(kTag, "Audio hardware -> IDLE (I2S released for light sleep)");
}

// ============================================================================
// DEDICATED AUDIO TASK LOOP
// ============================================================================

void AudioEngine::audioTaskEntry(void* arg) {
  static_cast<AudioEngine*>(arg)->taskLoop();
}

void AudioEngine::taskLoop() {
  Command cmd{};
  while (true) {
    // Block indefinitely with 0% CPU usage while Idle so tickless light sleep works!
    if (xQueueReceive(cmd_queue_, &cmd, portMAX_DELAY) != pdTRUE) {
      continue;
    }

    if (cmd.type == CommandType::StartRecord) {
      runRecordingSession(std::string(cmd.stream_id));
    } else if (cmd.type == CommandType::StartPlay) {
      runPlaybackSession(std::string(cmd.stream_id), cmd.sample_rate);
    }
  }
}

void AudioEngine::runRecordingSession(const std::string& stream_id) {
  notifyActivity(true);

  bool started = false;
  if (xSemaphoreTake(hw_mutex_, portMAX_DELAY) == pdTRUE) {
    started = enterMicModeLocked();
    xSemaphoreGive(hw_mutex_);
  }

  if (!started) {
    notifyActivity(false);
    AudioEvent ev{};
    ev.type = AudioEvent::Type::RecordingFinished;
    ev.stream_id = stream_id;
    ev.reason = "cancelled";
    ev.cancelled = true;
    pushEvent(std::move(ev));
    return;
  }

  adpcm::Encoder encoder;
  encoder.reset(0, 0);

  int16_t pcm_buf[kMaxSamplesPerCapture]{};
  uint8_t packet_buf[adpcm::kPacketHeaderSize + adpcm::kDefaultAdpcmBytes]{};

  // Discard the first ~150ms (6 frames @ 25ms) after M5.Mic.begin() so the
  // ES8311 ADC + digital HPF settles cleanly without sending a rail-to-rail
  // turn-on pop (peak=32768) to Whisper or falsely triggering VAD at t=0.
  constexpr uint32_t kMicSettleFrames = 6;
  constexpr uint32_t kNoiseCalibEndFrame = kMicSettleFrames + 4;

  uint16_t seq = 0;
  const uint32_t start_ms = nowMs();
  uint32_t last_speech_ms = start_ms;
  bool speech_detected = false;
  int consecutive_speech_frames = 0;
  float noise_floor_rms = 250.0f;
  float peak_rms = 0.0f;
  uint32_t frame_count = 0;
  uint32_t packets_tx = 0;

  std::string finish_reason = "user_stop";
  bool cancelled = false;
  bool pending_start_play = false;
  Command deferred_play_cmd{};

  while (true) {
    Command cmd{};
    bool should_stop = false;
    while (xQueueReceive(cmd_queue_, &cmd, 0) == pdTRUE) {
      if (cmd.type == CommandType::StopRecord) {
        finish_reason = (cmd.reason[0] != '\0') ? cmd.reason : "user_stop";
        should_stop = true;
        break;
      }
      if (cmd.type == CommandType::CancelRecord) {
        finish_reason = "cancelled";
        cancelled = true;
        should_stop = true;
        break;
      }
      if (cmd.type == CommandType::StartPlay) {
        finish_reason = "cancelled";
        cancelled = true;
        pending_start_play = true;
        deferred_play_cmd = cmd;
        should_stop = true;
        break;
      }
    }
    if (should_stop) {
      break;
    }

    size_t max_att = get_max_payload_ ? get_max_payload_() : 244;
    if (max_att < adpcm::kPacketHeaderSize + 14) {
      max_att = adpcm::kPacketHeaderSize + 14;
    }
    const size_t adpcm_bytes = std::min<size_t>(
        adpcm::kDefaultAdpcmBytes, max_att - adpcm::kPacketHeaderSize);
    const size_t samples_this_frame = adpcm_bytes * 2;

    if (!M5.Mic.record(pcm_buf, samples_this_frame, kDefaultSampleRate, false)) {
      vTaskDelay(pdMS_TO_TICKS(5));
      continue;
    }
    while (M5.Mic.isRecording()) {
      vTaskDelay(1);
    }

    const uint32_t now = nowMs();
    ++frame_count;

    // Discard ES8311 ADC startup pop frames completely (no BLE transmit, no VAD).
    if (frame_count <= kMicSettleFrames) {
      continue;
    }

    const float rms = computeRms(pcm_buf, samples_this_frame);
    if (rms > peak_rms) peak_rms = rms;
    updateAudioLevel(rms);

    // Calibrate ambient noise floor over the first 4 settled frames (~100ms).
    if (frame_count <= kNoiseCalibEndFrame) {
      noise_floor_rms = (frame_count == kMicSettleFrames + 1)
                            ? rms
                            : (noise_floor_rms * 0.7f + rms * 0.3f);
    } else if (!speech_detected) {
      if (rms < noise_floor_rms * 1.5f) {
        noise_floor_rms = noise_floor_rms * 0.92f + rms * 0.08f;
      }
    }

    const float speech_thresh =
        std::clamp(noise_floor_rms * 2.4f, 380.0f, 2200.0f);
    if (frame_count > kNoiseCalibEndFrame && rms >= speech_thresh) {
      ++consecutive_speech_frames;
      if (consecutive_speech_frames >= 2) {
        speech_detected = true;
        last_speech_ms = now;
      }
    } else {
      consecutive_speech_frames = 0;
    }

    const size_t pkt_len = encoder.encodePacket(
        seq++, pcm_buf, samples_this_frame, packet_buf, sizeof(packet_buf));
    if (pkt_len > 0 && on_packet_) {
      on_packet_(packet_buf, pkt_len);
      ++packets_tx;
    }

    const uint32_t elapsed = now - start_ms;
    if (elapsed >= kMaxRecordDurationMs) {
      finish_reason = "max_duration";
      ESP_LOGI(kTag, "Recording hit max duration (%ums)",
               static_cast<unsigned>(kMaxRecordDurationMs));
      break;
    }
    const uint32_t vad_stop_ms = vad_silence_ms_.load();
    if (speech_detected && (now - last_speech_ms >= vad_stop_ms)) {
      finish_reason = "vad_silence";
      ESP_LOGI(kTag, "VAD auto-stop after %ums silence (thresh=%ums, total=%ums)",
               static_cast<unsigned>(now - last_speech_ms),
               static_cast<unsigned>(vad_stop_ms),
               static_cast<unsigned>(elapsed));
      break;
    }
    if (!speech_detected && elapsed >= kNoSpeechTimeoutMs) {
      finish_reason = "vad_silence";
      ESP_LOGI(kTag, "No speech detected after %ums, stopping",
               static_cast<unsigned>(elapsed));
      break;
    }
  }

  ESP_LOGI(kTag,
           "Recording stats: pkts=%u, dur=%ums, peak_rms=%.1f, floor=%.1f, speech=%d, reason=%s",
           static_cast<unsigned>(packets_tx),
           static_cast<unsigned>(nowMs() - start_ms), peak_rms,
           noise_floor_rms, speech_detected ? 1 : 0, finish_reason.c_str());

  if (xSemaphoreTake(hw_mutex_, portMAX_DELAY) == pdTRUE) {
    enterIdleModeLocked();
    xSemaphoreGive(hw_mutex_);
  }

  notifyActivity(false);

  AudioEvent ev{};
  ev.type = AudioEvent::Type::RecordingFinished;
  ev.stream_id = stream_id;
  ev.reason = finish_reason;
  ev.cancelled = cancelled;
  pushEvent(std::move(ev));

  if (pending_start_play) {
    // Re-queue to front and unwind cleanly to taskLoop() to avoid mutual recursion.
    xQueueSendToFront(cmd_queue_, &deferred_play_cmd, 0);
  }
}

void AudioEngine::runPlaybackSession(const std::string& stream_id,
                                     uint32_t sample_rate) {
  // Acquire CPU_MAX + NO_LIGHT_SLEEP locks BEFORE starting speaker I2S so
  // clocks stay rock-solid throughout playback (zero DFS glitches).
  notifyActivity(true);

  bool started = false;
  if (xSemaphoreTake(hw_mutex_, portMAX_DELAY) == pdTRUE) {
    started = enterSpeakerModeLocked(sample_rate);
    xSemaphoreGive(hw_mutex_);
  }

  if (!started) {
    notifyActivity(false);
    return;
  }

  // Allow ES8311/AW88298 DAC & PA power rails to settle cleanly (eliminates pop).
  vTaskDelay(pdMS_TO_TICKS(25));

  {
    AudioEvent ev{};
    ev.type = AudioEvent::Type::PlaybackStarted;
    ev.stream_id = stream_id;
    pushEvent(std::move(ev));
  }

  adpcm::Decoder decoder;
  decoder.reset(0, 0);

  size_t ring_idx = 0;
  uint32_t last_pkt_ms = nowMs();
  bool pending_start_record = false;
  Command deferred_record_cmd{};

  // Playback telemetry counters (logged at end of stream).
  uint32_t packets_rx = 0;
  uint32_t seq_gaps = 0;
  uint32_t underruns = 0;
  uint32_t max_q_depth = 0;
  uint32_t chunks_submitted = 0;
  bool has_prev_seq = false;
  uint16_t expected_seq = 0;
  bool prebuffered = false;
  bool first_chunk = true;
  const uint32_t prebuf_start_ms = nowMs();

  auto checkCommands = [&](bool& should_stop) {
    Command cmd{};
    while (xQueueReceive(cmd_queue_, &cmd, 0) == pdTRUE) {
      if (cmd.type == CommandType::StopPlay) {
        should_stop = true;
        return;
      }
      if (cmd.type == CommandType::StartRecord) {
        pending_start_record = true;
        deferred_record_cmd = cmd;
        should_stop = true;
        return;
      }
      if (cmd.type == CommandType::EndPlay) {
        playback_end_flag_.store(true);
      }
      if (cmd.type == CommandType::StartPlay) {
        playback_end_flag_.store(false);
        last_pkt_ms = nowMs();
      }
    }
  };

  while (true) {
    bool should_stop = false;
    checkCommands(should_stop);
    if (should_stop) {
      break;
    }

    const UBaseType_t q_depth = uxQueueMessagesWaiting(playback_queue_);
    if (q_depth > max_q_depth) {
      max_q_depth = static_cast<uint32_t>(q_depth);
    }

    // 1. Jitter pre-buffering: build ~150-200ms cushion before starting DMA
    //    so BLE packet jitter NEVER causes 40Hz underrun buzz!
    if (!prebuffered) {
      const uint32_t waited_ms = nowMs() - prebuf_start_ms;
      if (q_depth >= kPrebufferPackets ||
          (playback_end_flag_.load() && q_depth > 0) ||
          (q_depth >= 3 && waited_ms >= kPrebufferMaxWaitMs)) {
        prebuffered = true;
        ESP_LOGI(kTag, "Playback prebuffered: q=%u pkts in %ums",
                 static_cast<unsigned>(q_depth),
                 static_cast<unsigned>(waited_ms));
      } else if (playback_end_flag_.load() && q_depth == 0) {
        break;
      } else if (nowMs() - last_pkt_ms >= kPlaybackIdleTimeoutMs) {
        break;
      } else {
        vTaskDelay(pdMS_TO_TICKS(8));
        continue;
      }
    }

    // 2. Coalesce up to 4 ADPCM packets (~1,600 samples = 100ms) into one
    //    contiguous PCM buffer slot to minimize DMA/resampler boundaries.
    int16_t* pcm_slot = spk_pcm_ring_[ring_idx];
    size_t total_samples = 0;

    PlaybackPacket pkt{};
    if (xQueueReceive(playback_queue_, &pkt, pdMS_TO_TICKS(20)) == pdTRUE) {
      auto decodeOne = [&](const PlaybackPacket& p) {
        last_pkt_ms = nowMs();
        adpcm::PacketHeader hdr{};
        const size_t avail = kPcmRingSlotSamples - total_samples;
        const size_t n = decoder.decodePacket(p.data, p.len,
                                              pcm_slot + total_samples,
                                              avail, &hdr);
        if (n > 0) {
          ++packets_rx;
          if (has_prev_seq && hdr.seq != expected_seq) {
            const uint16_t delta =
                static_cast<uint16_t>(hdr.seq - expected_seq);
            seq_gaps += delta;
          }
          expected_seq = static_cast<uint16_t>(hdr.seq + 1);
          has_prev_seq = true;
          total_samples += n;
        }
      };

      decodeOne(pkt);

      // Pull additional buffered packets up to kCoalesceTargetSamples (~100ms).
      while (total_samples + 400 <= kCoalesceTargetSamples) {
        const TickType_t wait_ticks =
            (M5.Speaker.isPlaying(0) >= 1 && !playback_end_flag_.load())
                ? pdMS_TO_TICKS(10)
                : 0;
        if (xQueueReceive(playback_queue_, &pkt, wait_ticks) == pdTRUE) {
          decodeOne(pkt);
        } else {
          break;
        }
      }

      if (total_samples > 0) {
        updateAudioLevel(computeRms(pcm_slot, total_samples));

        if (first_chunk) {
          applyFadeIn(pcm_slot, total_samples, kFadeSamples);
          first_chunk = false;
        }
        const bool is_final_chunk =
            playback_end_flag_.load() &&
            (uxQueueMessagesWaiting(playback_queue_) == 0);
        if (is_final_chunk) {
          applyFadeOut(pcm_slot, total_samples, kFadeSamples);
        }

        // Track mid-stream underruns (DMA ran dry before next chunk was queued).
        if (chunks_submitted > 0 && M5.Speaker.isPlaying(0) == 0) {
          ++underruns;
        }

        // Wait until M5.Speaker has a free queue slot (< 2 in flight) so we
        // NEVER overwrite a slot still being read by I2S DMA.
        while (M5.Speaker.isPlaying(0) >= 2) {
          checkCommands(should_stop);
          if (should_stop) break;
          vTaskDelay(pdMS_TO_TICKS(5));
        }
        if (should_stop) {
          break;
        }

        M5.Speaker.playRaw(pcm_slot, total_samples, sample_rate, false, 1, 0,
                           false);
        ring_idx = (ring_idx + 1) % kPcmRingSlots;
        ++chunks_submitted;
      }
    } else {
      // Queue temporarily empty: decay level meter and check clean stream end.
      audio_level_.store(audio_level_.load() * 0.65f);
      const bool done_playing = !M5.Speaker.isPlaying(0);
      const uint32_t idle_ms = nowMs() - last_pkt_ms;
      if ((playback_end_flag_.load() && done_playing) ||
          (idle_ms >= kPlaybackIdleTimeoutMs && done_playing)) {
        break;
      }
    }
  }

  // Wait briefly for the final queued DMA buffer to finish cleanly before
  // shutting down the PA (unless preempted by StopPlay / Tap-to-Talk).
  if (!pending_start_record) {
    uint32_t drain_start = nowMs();
    while (M5.Speaker.isPlaying(0) && (nowMs() - drain_start < 400)) {
      vTaskDelay(pdMS_TO_TICKS(10));
    }
    vTaskDelay(pdMS_TO_TICKS(15));
  }

  ESP_LOGI(kTag,
           "Playback stats: pkts=%u, seq_gaps=%u, underruns=%u, max_q=%u, chunks=%u",
           static_cast<unsigned>(packets_rx), static_cast<unsigned>(seq_gaps),
           static_cast<unsigned>(underruns), static_cast<unsigned>(max_q_depth),
           static_cast<unsigned>(chunks_submitted));

  if (xSemaphoreTake(hw_mutex_, portMAX_DELAY) == pdTRUE) {
    enterIdleModeLocked();
    xSemaphoreGive(hw_mutex_);
  }

  playback_end_flag_.store(false);
  xQueueReset(playback_queue_);
  notifyActivity(false);

  {
    AudioEvent ev{};
    ev.type = AudioEvent::Type::PlaybackFinished;
    ev.stream_id = stream_id;
    pushEvent(std::move(ev));
  }

  if (pending_start_record) {
    // Re-queue to front and unwind cleanly to taskLoop() to avoid mutual recursion.
    xQueueSendToFront(cmd_queue_, &deferred_record_cmd, 0);
  }
}

}  // namespace marvin
