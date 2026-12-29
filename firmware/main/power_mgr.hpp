#pragma once

#include <cstdint>

#include "esp_pm.h"

namespace marvin {

enum class DisplayPowerState : uint8_t {
  Active,
  Dimmed,
  Asleep,
};

struct BatteryTelemetry {
  int level_pct = 100;
  bool charging = false;
  int voltage_mv = 4100;
};

class PowerMgr {
 public:
  static constexpr uint8_t kDefaultBrightness = 200;
  static constexpr uint8_t kMinBrightness = 10;
  static constexpr uint32_t kDefaultDimTimeoutMs = 20000;
  static constexpr uint32_t kDefaultSleepTimeoutMs = 60000;
  static constexpr uint32_t kBatteryPollIntervalMs = 15000;

  PowerMgr() = default;
  ~PowerMgr();

  PowerMgr(const PowerMgr&) = delete;
  PowerMgr& operator=(const PowerMgr&) = delete;

  bool init(uint32_t now_ms);

  // Runtime-configurable display power settings (persisted in NVS by app_main).
  void setBrightness(uint8_t brightness);
  uint8_t brightness() const { return active_brightness_; }

  void setDimTimeoutMs(uint32_t ms);
  uint32_t dimTimeoutMs() const { return dim_timeout_ms_; }

  // 0 disables automatic backlight sleep (always-on desk mode).
  void setSleepTimeoutMs(uint32_t ms);
  uint32_t sleepTimeoutMs() const { return sleep_timeout_ms_; }

  // Resets idle timer and wakes/brightens display immediately.
  // Returns true if the screen just transitioned from Asleep -> Active.
  bool notifyActivity(uint32_t now_ms);

  // Updates display dim/sleep state and periodically polls AXP2101 telemetry.
  // Returns true if battery telemetry changed significantly or screen awake state changed.
  bool update(uint32_t now_ms, bool keep_awake);

  // Acquires/releases ESP_PM_CPU_FREQ_MAX and ESP_PM_NO_LIGHT_SLEEP while I2S
  // audio is streaming so DMA clocks stay rock-solid, then lets tickless light
  // sleep re-engage the instant audio returns to Idle.
  void setAudioActive(bool active);

  // Acquires/releases CPU boost (without blocking light sleep during idle ticks).
  void setUiActive(bool active);

  DisplayPowerState displayState() const { return display_state_; }
  bool isScreenAwake() const { return display_state_ != DisplayPowerState::Asleep; }
  const BatteryTelemetry& battery() const { return battery_; }
  uint32_t idleDurationMs(uint32_t now_ms) const {
    return (now_ms >= last_activity_ms_) ? (now_ms - last_activity_ms_) : 0;
  }

 private:
  bool pollBattery();
  void applyDisplayState(DisplayPowerState next);
  uint8_t dimmedBrightness() const;

  DisplayPowerState display_state_ = DisplayPowerState::Active;
  BatteryTelemetry battery_{};
  uint8_t active_brightness_ = kDefaultBrightness;
  uint32_t dim_timeout_ms_ = kDefaultDimTimeoutMs;
  uint32_t sleep_timeout_ms_ = kDefaultSleepTimeoutMs;
  uint32_t last_activity_ms_ = 0;
  uint32_t last_battery_poll_ms_ = 0;

  bool audio_locks_held_ = false;
  bool ui_boost_held_ = false;

#if CONFIG_PM_ENABLE
  esp_pm_lock_handle_t cpu_lock_ = nullptr;
  esp_pm_lock_handle_t no_sleep_lock_ = nullptr;
  esp_pm_lock_handle_t ui_cpu_lock_ = nullptr;
#endif
};

}  // namespace marvin
