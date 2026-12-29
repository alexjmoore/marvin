#include <M5Unified.h>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <string>

#include "audio_engine.hpp"
#include "ble_service.hpp"
#include "esp_log.h"
#include "esp_timer.h"
#include "faces/face_manager.hpp"
#include "faces/face_types.hpp"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "power_mgr.hpp"
#include "protocol.hpp"
#include "ui_controller.hpp"

namespace {

constexpr const char* kTag = "marvin_main";

uint32_t nowMs() {
  return static_cast<uint32_t>(esp_timer_get_time() / 1000ULL);
}

const char* expressionName(marvin::faces::Expression expr) {
  using marvin::faces::Expression;
  switch (expr) {
    case Expression::Idle:
      return "idle";
    case Expression::Sleepy:
      return "sleepy";
    case Expression::Listening:
      return "listening";
    case Expression::Thinking:
      return "thinking";
    case Expression::Working:
      return "working";
    case Expression::Speaking:
      return "speaking";
    case Expression::ReviewNeeded:
      return "review_needed";
    case Expression::Happy:
      return "happy";
    case Expression::Error:
      return "error";
  }
  return "idle";
}

bool isHighActivityExpression(marvin::faces::Expression expr) {
  using marvin::faces::Expression;
  return expr == Expression::Listening || expr == Expression::Thinking ||
         expr == Expression::Working || expr == Expression::Speaking ||
         expr == Expression::ReviewNeeded;
}

void initNvs() {
  esp_err_t ret = nvs_flash_init();
  if (ret == ESP_ERR_NVS_NO_FREE_PAGES ||
      ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    ESP_LOGW(kTag, "NVS partition truncated/new version, erasing...");
    ESP_ERROR_CHECK(nvs_flash_erase());
    ret = nvs_flash_init();
  }
  ESP_ERROR_CHECK(ret);
}

}  // namespace

extern "C" void app_main(void) {
  ESP_LOGI(kTag, "=== Marvin CoreS3 Companion Firmware Starting ===");
  initNvs();

  // Initialize M5Unified: keep IMU enabled for automatic screen rotation across
  // all 4 orientations, and keep internal_spk/internal_mic enabled during
  // M5.begin(cfg) so M5Unified registers the board's I2S pinmaps & codec
  // callbacks, then immediately end both so I2S stays powered down for tickless
  // light sleep until AudioEngine enters half-duplex Mic or Speaker mode.
  auto cfg = M5.config();
  cfg.clear_display = true;
  cfg.internal_imu = true;
  cfg.internal_rtc = false;
  cfg.internal_spk = true;
  cfg.internal_mic = true;
  cfg.external_spk = false;
  M5.begin(cfg);
  M5.Speaker.end();
  M5.Mic.end();

  // Default landscape startup rotation (M5StickS3: rot=1 -> 240x135, CoreS3: rot=0 -> 320x240).
  const uint8_t initial_rot =
      (M5.getBoard() == m5::board_t::board_M5StickS3) ? 1u : 0u;
  M5.Display.setRotation(initial_rot);

  const bool imu_enabled = M5.Imu.isEnabled();
  float init_ax = 0.0f, init_ay = 0.0f, init_az = 0.0f;
  if (imu_enabled) {
    M5.Imu.getAccel(&init_ax, &init_ay, &init_az);
  }
  ESP_LOGI(kTag,
           "M5Unified board=%d display=%dx%d rot=%u imu=%d accel=(%.2f,%.2f,%.2f)",
           static_cast<int>(M5.getBoard()),
           static_cast<int>(M5.Display.width()),
           static_cast<int>(M5.Display.height()),
           static_cast<unsigned>(initial_rot), imu_enabled ? 1 : 0,
           init_ax, init_ay, init_az);

  const uint32_t boot_ms = nowMs();

  // Keep large subsystem objects in static storage (BSS) rather than on the
  // main_task FreeRTOS stack (AudioEngine holds a 4KB DMA PCM ring + event ring).
  static marvin::PowerMgr power_mgr;
  static marvin::faces::FaceManager face_manager;
  static marvin::BleService ble;
  static marvin::AudioEngine audio;
  static marvin::UiController ui;

  power_mgr.init(boot_ms);
  face_manager.init();

  // Shared application state (owned & mutated only on app_main task).
  marvin::DeviceSettings device_settings{};
  device_settings.rotation = initial_rot;
  marvin::faces::Expression base_expression = marvin::faces::Expression::Idle;
  std::string active_conversation_id;
  std::string active_voice_stream_id;
  uint32_t voice_stream_counter = 0;
  bool pending_auto_record = false;
  std::string auto_record_conv_id;
  uint32_t talk_request_deadline_ms = 0;
  std::atomic<bool> ble_conn_changed{false};
  std::atomic<bool> ble_just_connected{false};

  auto pushStatusTelemetry = [&](bool notify) {
    const auto& bat = power_mgr.battery();
    marvin::faces::Expression cur_expr = base_expression;
    if (audio.isRecording()) {
      cur_expr = marvin::faces::Expression::Listening;
    } else if (audio.isPlaying()) {
      cur_expr = marvin::faces::Expression::Speaking;
    }
    const std::string status_json = marvin::proto::makeStatusJson(
        bat.level_pct, bat.charging, audio.isMuted(),
        marvin::faces::FaceManager::themeName(face_manager.theme()),
        expressionName(cur_expr), power_mgr.isScreenAwake(), audio.volume(),
        power_mgr.brightness(), device_settings.auto_rotate, ui.rotation());
    ble.updateStatus(status_json, notify);
  };

  auto beginTapToTalk = [&](const std::string& conv_id) {
    if (!ble.isConnected()) {
      ui.setToast("Connect PC over BLE first", nowMs(), 2200);
      return;
    }
    ++voice_stream_counter;
    char id_buf[32];
    std::snprintf(id_buf, sizeof(id_buf), "mic-%lu",
                  static_cast<unsigned long>(voice_stream_counter));
    active_voice_stream_id = id_buf;

    ble.setFastMode(true);
    ble.sendCtrlJson(marvin::proto::makeVoiceStart(
        active_voice_stream_id, marvin::proto::kAudioSampleRateHz, conv_id));
    audio.startRecording(active_voice_stream_id);
    ui.setStatusText("Listening...");
    power_mgr.notifyActivity(nowMs());
  };

  // Requests a snappy half-duplex spoken prompt ("Yes?" / "Mmm?" / "Go ahead?")
  // from host daemon via CTRL_TX "talk_request", falling back cleanly to direct
  // mic capture after 650ms (or immediately when muted).
  auto requestTapToTalk = [&](const std::string& conv_id) {
    if (!ble.isConnected()) {
      ui.setToast("Connect PC over BLE first", nowMs(), 2200);
      return;
    }
    // If muted, skip spoken cue wait and start recording immediately.
    if (audio.isMuted()) {
      pending_auto_record = false;
      talk_request_deadline_ms = 0;
      beginTapToTalk(conv_id);
      return;
    }
    const uint32_t now_t = nowMs();
    base_expression = marvin::faces::Expression::Listening;
    ui.setStatusText("Listening...");
    power_mgr.notifyActivity(now_t);
    ble.setFastMode(true);
    pending_auto_record = true;
    auto_record_conv_id = conv_id;
    talk_request_deadline_ms = now_t + 650;
    ble.sendCtrlJson(marvin::proto::makeTalkRequest(conv_id));
    pushStatusTelemetry(false);
  };

  // Wire UI callbacks.
  marvin::UiCallbacks ui_cbs{};
  ui_cbs.on_face_tap = [&]() {
    if (audio.isRecording()) {
      audio.stopRecording("user_tap");
    } else if (pending_auto_record) {
      // Barge-in: user tapped again while cue is loading/playing -> record now!
      pending_auto_record = false;
      talk_request_deadline_ms = 0;
      if (audio.isPlaying()) {
        audio.stopPlayback();
      }
      beginTapToTalk(auto_record_conv_id);
    } else {
      requestTapToTalk(active_conversation_id);
    }
  };
  ui_cbs.on_theme_changed = [&](marvin::faces::FaceTheme theme) {
    device_settings.theme = theme;
    ble.sendCtrlJson(marvin::proto::makeThemeChanged(
        marvin::faces::FaceManager::themeName(theme)));
    pushStatusTelemetry(true);
  };
  ui_cbs.on_mute_changed = [&](bool muted) {
    device_settings.muted = muted;
    audio.setMuted(muted);
    ble.sendCtrlJson(marvin::proto::makeMuteChanged(muted));
    pushStatusTelemetry(true);
  };
  ui_cbs.on_review_action = [&](const marvin::ReviewCard& card,
                                const char* action) {
    if (std::string(action) == "speak") {
      if (audio.isRecording()) {
        audio.stopRecording("user_tap");
      } else if (pending_auto_record) {
        pending_auto_record = false;
        talk_request_deadline_ms = 0;
        if (audio.isPlaying()) {
          audio.stopPlayback();
        }
        beginTapToTalk(card.conversation_id);
      } else {
        active_conversation_id = card.conversation_id;
        ble.sendCtrlJson(marvin::proto::makeReviewAction(
            card.id, card.conversation_id, "speak", ""));
        requestTapToTalk(card.conversation_id);
      }
      return;
    }

    // "continue" or "dismiss"
    ble.sendCtrlJson(marvin::proto::makeReviewAction(
        card.id, card.conversation_id, action, ""));
    if (std::string(action) == "continue") {
      base_expression = marvin::faces::Expression::Thinking;
      ui.setStatusText("Continuing...");
    } else {
      base_expression = marvin::faces::Expression::Idle;
      ui.setStatusText("Ready");
    }
    pushStatusTelemetry(true);
  };

  ui.init(face_manager, std::move(ui_cbs));

  // Restore all NVS persisted device settings.
  ui.loadDeviceSettingsFromNvs(device_settings);
  face_manager.setTheme(device_settings.theme);
  audio.setMuted(device_settings.muted);
  audio.setVolume(device_settings.volume);
  audio.setVadSilenceMs(device_settings.vad_silence_ms);
  ui.setMuted(device_settings.muted);
  power_mgr.setBrightness(device_settings.brightness);
  power_mgr.setDimTimeoutMs(
      static_cast<uint32_t>(device_settings.dim_timeout_s) * 1000u);
  power_mgr.setSleepTimeoutMs(
      static_cast<uint32_t>(device_settings.sleep_timeout_s) * 1000u);
  if (device_settings.rotation != ui.rotation()) {
    ui.setRotation(device_settings.rotation);
  }

  // Initialize Half-Duplex AudioEngine.
  audio.init(
      [&](const uint8_t* data, size_t len) { ble.sendAudioPacket(data, len); },
      [&]() -> size_t { return ble.maxAttPayload(); },
      [&](bool active) {
        power_mgr.setAudioActive(active);
        ble.setFastMode(active);
      });

  // Initialize NimBLE GATT Service.
  ble.setAudioDownCallback([&](const uint8_t* data, size_t len) {
    audio.pushPlaybackPacket(data, len);
  });
  ble.setConnectionCallback([&](bool connected) {
    ble_just_connected.store(connected);
    ble_conn_changed.store(true);
  });
  ble.init();
  pushStatusTelemetry(false);

  // IMU auto-rotation state (polled ~8Hz ONLY when display is awake).
  constexpr uint32_t kImuPollIntervalMs = 120;
  constexpr uint32_t kImuRotateDebounceMs = 450;
  constexpr float kImuDomThreshG = 0.65f;
  constexpr float kImuCrossThreshG = 0.38f;
  uint32_t last_imu_poll_ms = 0;
  int pending_rot = -1;
  uint32_t pending_rot_since_ms = 0;

  ESP_LOGI(kTag, "Entering adaptive low-power main loop");

  // Main FreeRTOS loop: 30fps active, ~8fps idle, 0fps when screen asleep.
  while (true) {
    const uint32_t now = nowMs();

    // 1. Handle BLE connect/disconnect transitions cleanly on main task.
    if (ble_conn_changed.exchange(false)) {
      const bool connected = ble_just_connected.load();
      power_mgr.notifyActivity(now);
      if (connected) {
        ui.setStatusText("Connected");
        ui.setToast("BLE Connected", now, 2000);
        pushStatusTelemetry(true);
      } else {
        pending_auto_record = false;
        talk_request_deadline_ms = 0;
        if (audio.isRecording()) audio.cancelRecording();
        if (audio.isPlaying()) audio.stopPlayback();
        base_expression = marvin::faces::Expression::Idle;
        ui.setStatusText("Advertising BLE");
        ui.setToast("BLE Disconnected", now, 2200);
      }
    }

    // 2. Drain incoming BLE CTRL_RX JSON messages.
    std::string raw_json;
    while (ble.popCtrlMessage(raw_json)) {
      marvin::proto::CtrlRxMessage msg{};
      if (!marvin::proto::parseCtrlRx(raw_json, msg)) {
        ESP_LOGW(kTag, "Ignoring unknown/invalid CTRL_RX JSON");
        continue;
      }

      switch (msg.type) {
        case marvin::proto::CtrlRxType::State: {
          marvin::faces::Expression parsed = base_expression;
          if (!msg.expression.empty() &&
              marvin::faces::FaceManager::parseExpression(msg.expression.c_str(),
                                                          parsed)) {
            if (parsed != base_expression &&
                parsed != marvin::faces::Expression::Idle &&
                parsed != marvin::faces::Expression::Sleepy) {
              power_mgr.notifyActivity(now);
            }
            base_expression = parsed;
          }
          ui.setStatusText(msg.status, msg.task);
          break;
        }

        case marvin::proto::CtrlRxType::ReviewCard: {
          power_mgr.notifyActivity(now);
          marvin::ReviewCard card{};
          card.id = msg.id;
          card.conversation_id = msg.conversation_id;
          card.title = msg.title;
          card.summary = msg.summary;
          card.actions = msg.actions;
          card.speak = msg.speak;
          if (!card.conversation_id.empty()) {
            active_conversation_id = card.conversation_id;
          }
          base_expression = marvin::faces::Expression::ReviewNeeded;
          ui.showReviewCard(card);
          ui.setStatusText("Review Needed", card.title);
          pushStatusTelemetry(true);
          break;
        }

        case marvin::proto::CtrlRxType::ClearReview: {
          ui.clearReviewCard(msg.id);
          if (!ui.hasReviewCard() &&
              base_expression == marvin::faces::Expression::ReviewNeeded) {
            base_expression = marvin::faces::Expression::Idle;
            ui.setStatusText("Ready", "");
          }
          break;
        }

        case marvin::proto::CtrlRxType::SetTheme: {
          marvin::faces::FaceTheme parsed_theme = face_manager.theme();
          if (marvin::faces::FaceManager::parseTheme(msg.theme.c_str(),
                                                     parsed_theme)) {
            power_mgr.notifyActivity(now);
            device_settings.theme = parsed_theme;
            ui.setTheme(parsed_theme, true, false);
            ui.setToast(std::string("Theme: ") +
                            marvin::faces::FaceManager::themeName(parsed_theme),
                        now, 1800);
            pushStatusTelemetry(true);
          }
          break;
        }

        case marvin::proto::CtrlRxType::SetSettings: {
          bool changed = false;
          if (msg.settings_theme.has_value()) {
            marvin::faces::FaceTheme parsed_theme = device_settings.theme;
            if (marvin::faces::FaceManager::parseTheme(
                    msg.settings_theme->c_str(), parsed_theme)) {
              device_settings.theme = parsed_theme;
              ui.setTheme(parsed_theme, false, false);
              changed = true;
            }
          }
          if (msg.settings_volume.has_value()) {
            device_settings.volume = *msg.settings_volume;
            audio.setVolume(device_settings.volume);
            changed = true;
          }
          if (msg.settings_muted.has_value()) {
            device_settings.muted = *msg.settings_muted;
            audio.setMuted(device_settings.muted);
            ui.setMuted(device_settings.muted);
            changed = true;
          }
          if (msg.settings_brightness.has_value()) {
            device_settings.brightness = *msg.settings_brightness;
            power_mgr.setBrightness(device_settings.brightness);
            changed = true;
          }
          if (msg.settings_dim_timeout_s.has_value()) {
            device_settings.dim_timeout_s =
                static_cast<uint16_t>(*msg.settings_dim_timeout_s);
            power_mgr.setDimTimeoutMs(
                static_cast<uint32_t>(device_settings.dim_timeout_s) * 1000u);
            changed = true;
          }
          if (msg.settings_sleep_timeout_s.has_value()) {
            device_settings.sleep_timeout_s =
                static_cast<uint16_t>(*msg.settings_sleep_timeout_s);
            power_mgr.setSleepTimeoutMs(
                static_cast<uint32_t>(device_settings.sleep_timeout_s) * 1000u);
            changed = true;
          }
          if (msg.settings_auto_rotate.has_value()) {
            device_settings.auto_rotate = *msg.settings_auto_rotate;
            if (!device_settings.auto_rotate) {
              pending_rot = -1;
            }
            changed = true;
          }
          if (msg.settings_rotation.has_value()) {
            device_settings.rotation = *msg.settings_rotation & 3u;
            if (!device_settings.auto_rotate) {
              ui.setRotation(device_settings.rotation);
              pending_rot = -1;
            }
            changed = true;
          }
          if (msg.settings_vad_silence_ms.has_value()) {
            device_settings.vad_silence_ms =
                static_cast<uint16_t>(*msg.settings_vad_silence_ms);
            audio.setVadSilenceMs(device_settings.vad_silence_ms);
            changed = true;
          }
          if (changed) {
            power_mgr.notifyActivity(now);
            ui.saveDeviceSettingsToNvs(device_settings);
            ui.setToast("Settings updated", now, 2000);
            pushStatusTelemetry(true);
            ESP_LOGI(kTag,
                     "Applied BLE set_settings: theme=%s vol=%u muted=%d bright=%u dim=%us sleep=%us autorot=%d rot=%u vad=%ums",
                     marvin::faces::FaceManager::themeName(device_settings.theme),
                     static_cast<unsigned>(device_settings.volume),
                     device_settings.muted ? 1 : 0,
                     static_cast<unsigned>(device_settings.brightness),
                     static_cast<unsigned>(device_settings.dim_timeout_s),
                     static_cast<unsigned>(device_settings.sleep_timeout_s),
                     device_settings.auto_rotate ? 1 : 0,
                     static_cast<unsigned>(ui.rotation()),
                     static_cast<unsigned>(device_settings.vad_silence_ms));
          }
          break;
        }

        case marvin::proto::CtrlRxType::AudioStart: {
          power_mgr.notifyActivity(now);
          ble.setFastMode(true);
          if (msg.auto_record) {
            pending_auto_record = true;
            talk_request_deadline_ms = 0;  // Cancel fallback; cue is arriving
            if (!msg.conversation_id.empty()) {
              auto_record_conv_id = msg.conversation_id;
            }
          }
          audio.startPlayback(msg.stream_id, msg.sample_rate);
          break;
        }

        case marvin::proto::CtrlRxType::AudioEnd: {
          audio.endPlayback(msg.stream_id);
          break;
        }

        case marvin::proto::CtrlRxType::Toast: {
          power_mgr.notifyActivity(now);
          ui.setToast(msg.text, now, 3200);
          break;
        }

        case marvin::proto::CtrlRxType::Ping: {
          ble.sendCtrlJson(marvin::proto::makePong(msg.ts));
          break;
        }

        default:
          break;
      }
    }

    // 3. Drain AudioEngine events (recording finished, playback started/finished).
    marvin::AudioEvent aev{};
    while (audio.popEvent(aev)) {
      if (aev.type == marvin::AudioEvent::Type::RecordingFinished) {
        if (aev.cancelled) {
          ble.sendCtrlJson(marvin::proto::makeVoiceCancel(aev.stream_id));
        } else {
          ble.sendCtrlJson(
              marvin::proto::makeVoiceEnd(aev.stream_id, aev.reason.c_str()));
          base_expression = marvin::faces::Expression::Thinking;
          ui.setStatusText("Thinking...");
        }
        // Clear review card once voice reply finishes submitting.
        if (!aev.cancelled && ui.hasReviewCard()) {
          ui.clearReviewCard();
        }
        ble.setFastMode(false);
        pushStatusTelemetry(true);
      } else if (aev.type == marvin::AudioEvent::Type::PlaybackStarted) {
        ui.setStatusText("Speaking...");
        pushStatusTelemetry(false);
      } else if (aev.type == marvin::AudioEvent::Type::PlaybackFinished) {
        if (pending_auto_record) {
          pending_auto_record = false;
          talk_request_deadline_ms = 0;
          beginTapToTalk(auto_record_conv_id);
          pushStatusTelemetry(false);
        } else if (!audio.isRecording()) {
          ble.setFastMode(false);
          if (ui.hasReviewCard()) {
            base_expression = marvin::faces::Expression::ReviewNeeded;
            ui.setStatusText("Review Needed");
          } else if (base_expression == marvin::faces::Expression::Speaking) {
            base_expression = marvin::faces::Expression::Idle;
            ui.setStatusText("Ready");
          }
          pushStatusTelemetry(false);
        }
      }
    }

    // 3b. Fallback timer for talk_request: if daemon didn't send a cue within
    //     650ms (e.g. voice_cues=false or tts_enabled=false), open mic anyway!
    if (pending_auto_record && talk_request_deadline_ms != 0 &&
        now >= talk_request_deadline_ms) {
      pending_auto_record = false;
      talk_request_deadline_ms = 0;
      beginTapToTalk(auto_record_conv_id);
    }

    // 4. Poll touch & physical buttons (CoreS3 touchscreen + M5StickS3 BtnA/BtnB).
    M5.update();
    const bool has_touch = M5.Touch.isEnabled();
    const auto touch = M5.Touch.getDetail();
    const bool btn_any =
        M5.BtnA.wasPressed() || M5.BtnB.wasPressed() || M5.BtnPWR.wasPressed();

    if (!power_mgr.isScreenAwake()) {
      if ((has_touch && (touch.wasPressed() || touch.isPressed())) || btn_any) {
        if (power_mgr.notifyActivity(now)) {
          ui.markInteraction(now);
          ble.sendCtrlJson(marvin::proto::makeWake());
          pushStatusTelemetry(true);
        }
      }
    } else {
      if (has_touch &&
          (touch.wasPressed() || touch.isPressed() || touch.wasReleased())) {
        power_mgr.notifyActivity(now);
        ui.handleTouch(touch, now);
      }

      // Physical button controls (M5StickS3 / CoreS3 side buttons):
      // - Face View: BtnA click = Tap-to-Talk, BtnB click = cycle theme, BtnB hold = mute
      // - Review Card: BtnA click = Continue (or stop rec), BtnB click = Speak, BtnB hold = Dismiss
      if (M5.BtnA.wasClicked()) {
        power_mgr.notifyActivity(now);
        ui.markInteraction(now);
        if (audio.isRecording()) {
          audio.stopRecording("user_tap");
        } else if (pending_auto_record) {
          // Barge-in: cancel spoken cue and open mic immediately!
          pending_auto_record = false;
          talk_request_deadline_ms = 0;
          if (audio.isPlaying()) {
            audio.stopPlayback();
          }
          beginTapToTalk(auto_record_conv_id);
        } else if (ui.hasReviewCard()) {
          ui.triggerReviewAction("continue");
        } else {
          requestTapToTalk(active_conversation_id);
        }
      } else if (M5.BtnB.wasClicked()) {
        power_mgr.notifyActivity(now);
        ui.markInteraction(now);
        if (ui.hasReviewCard()) {
          ui.triggerReviewAction("speak");
        } else {
          ui.cycleTheme(+1, now);
        }
      } else if (M5.BtnB.wasHold()) {
        power_mgr.notifyActivity(now);
        ui.markInteraction(now);
        if (ui.hasReviewCard()) {
          ui.triggerReviewAction("dismiss");
        } else {
          ui.toggleMute(now);
        }
      }
    }

    // 5. IMU auto-rotation (8Hz ONLY while screen is awake, auto_rotate is on,
    //    and audio is idle so Core 0 never collides with ES8311 internal I2C).
    if (imu_enabled && device_settings.auto_rotate &&
        power_mgr.isScreenAwake() && !audio.isActive() &&
        (now - last_imu_poll_ms >= kImuPollIntervalMs)) {
      last_imu_poll_ms = now;
      float ax = 0.0f, ay = 0.0f, az = 0.0f;
      if (M5.Imu.getAccel(&ax, &ay, &az)) {
        int candidate = -1;
        if (ay > kImuDomThreshG && std::fabs(ax) < kImuCrossThreshG) {
          candidate = 0;
        } else if (ax > kImuDomThreshG && std::fabs(ay) < kImuCrossThreshG) {
          candidate = 1;
        } else if (ay < -kImuDomThreshG && std::fabs(ax) < kImuCrossThreshG) {
          candidate = 2;
        } else if (ax < -kImuDomThreshG && std::fabs(ay) < kImuCrossThreshG) {
          candidate = 3;
        }

        if (candidate >= 0 && candidate != static_cast<int>(ui.rotation())) {
          if (candidate != pending_rot) {
            pending_rot = candidate;
            pending_rot_since_ms = now;
          } else if (now - pending_rot_since_ms >= kImuRotateDebounceMs) {
            ui.setRotation(static_cast<uint8_t>(candidate));
            device_settings.rotation = static_cast<uint8_t>(candidate);
            ui.markInteraction(now);
            power_mgr.notifyActivity(now);
            pending_rot = -1;
            pushStatusTelemetry(false);
            ESP_LOGI(kTag,
                     "IMU auto-rotate -> rot=%d (%dx%d) accel=(%.2f,%.2f,%.2f)",
                     candidate, static_cast<int>(M5.Display.width()),
                     static_cast<int>(M5.Display.height()), ax, ay, az);
          }
        } else {
          pending_rot = -1;
        }
      }
    }

    // 6. Update PowerMgr (battery polling + 20s dim + 60s backlight sleep)
    //    and BLE connection interval optimization.
    const bool keep_awake = audio.isActive();
    if (power_mgr.update(now, keep_awake)) {
      pushStatusTelemetry(true);
    }

    const bool recent_touch = (now - ui.lastTouchMs()) < 4000;
    const bool active_mode =
        audio.isActive() || recent_touch || ui.hasActiveToast(now) ||
        isHighActivityExpression(base_expression);
    power_mgr.setUiActive(active_mode && power_mgr.isScreenAwake());
    ble.setFastMode(audio.isActive() || recent_touch);
    ble.poll(now);

    // 6. Adaptive rendering cadence:
    //    - 0 FPS when screen asleep (100ms tickless light-sleep interval)
    //    - ~30 FPS when active (33ms)
    //    - ~8 FPS when idle/sleepy (125ms)
    if (!power_mgr.isScreenAwake()) {
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }

    marvin::UiRenderContext rctx{};
    if (audio.isRecording()) {
      rctx.expression = marvin::faces::Expression::Listening;
    } else if (audio.isPlaying()) {
      rctx.expression = marvin::faces::Expression::Speaking;
    } else if (power_mgr.displayState() == marvin::DisplayPowerState::Dimmed &&
               base_expression == marvin::faces::Expression::Idle) {
      rctx.expression = marvin::faces::Expression::Sleepy;
    } else {
      rctx.expression = base_expression;
    }

    rctx.audio_level = audio.audioLevel();
    rctx.battery_pct = power_mgr.battery().level_pct;
    rctx.charging = power_mgr.battery().charging;
    rctx.ble_connected = ble.isConnected();
    rctx.muted = audio.isMuted();
    rctx.is_recording = audio.isRecording();
    rctx.is_speaking = audio.isPlaying();
    rctx.now_ms = now;

    ui.render(rctx);

    vTaskDelay(pdMS_TO_TICKS(active_mode ? 33 : 125));
  }
}
