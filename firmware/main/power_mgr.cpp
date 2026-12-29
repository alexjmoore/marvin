#include "power_mgr.hpp"

#include <M5Unified.h>
#include <algorithm>
#include <cstdlib>

#include "esp_log.h"

namespace marvin {

namespace {
constexpr const char* kTag = "marvin_pwr";
}  // namespace

PowerMgr::~PowerMgr() {
  setAudioActive(false);
  setUiActive(false);
#if CONFIG_PM_ENABLE
  if (cpu_lock_ != nullptr) esp_pm_lock_delete(cpu_lock_);
  if (no_sleep_lock_ != nullptr) esp_pm_lock_delete(no_sleep_lock_);
  if (ui_cpu_lock_ != nullptr) esp_pm_lock_delete(ui_cpu_lock_);
#endif
}

bool PowerMgr::init(uint32_t now_ms) {
  last_activity_ms_ = now_ms;
  last_battery_poll_ms_ = 0;

#if CONFIG_PM_ENABLE
  esp_pm_config_t pm_cfg = {};
  pm_cfg.max_freq_mhz = 240;
  pm_cfg.min_freq_mhz = 40;
  pm_cfg.light_sleep_enable = true;

  esp_err_t err = esp_pm_configure(&pm_cfg);
  if (err != ESP_OK) {
    ESP_LOGW(kTag, "esp_pm_configure(240/40MHz + light sleep) failed: %s",
             esp_err_to_name(err));
  } else {
    ESP_LOGI(kTag, "ESP-IDF DFS (40-240MHz) + tickless light sleep enabled");
  }

  esp_pm_lock_create(ESP_PM_CPU_FREQ_MAX, 0, "marvin_audio_cpu", &cpu_lock_);
  esp_pm_lock_create(ESP_PM_NO_LIGHT_SLEEP, 0, "marvin_audio_noslp",
                     &no_sleep_lock_);
  esp_pm_lock_create(ESP_PM_CPU_FREQ_MAX, 0, "marvin_ui_cpu", &ui_cpu_lock_);
#else
  ESP_LOGW(kTag, "CONFIG_PM_ENABLE not enabled in sdkconfig");
#endif

  // Enable AXP2101 battery charging & sane backlight brightness.
  M5.Power.setBatteryCharge(true);
  applyDisplayState(DisplayPowerState::Active);
  pollBattery();
  last_battery_poll_ms_ = now_ms;
  return true;
}

void PowerMgr::setBrightness(uint8_t brightness) {
  active_brightness_ = std::max<uint8_t>(kMinBrightness, brightness);
  if (display_state_ == DisplayPowerState::Active) {
    M5.Display.setBrightness(active_brightness_);
  } else if (display_state_ == DisplayPowerState::Dimmed) {
    M5.Display.setBrightness(dimmedBrightness());
  }
}

void PowerMgr::setDimTimeoutMs(uint32_t ms) {
  dim_timeout_ms_ = std::clamp<uint32_t>(ms, 5000u, 600000u);
}

void PowerMgr::setSleepTimeoutMs(uint32_t ms) {
  if (ms == 0) {
    sleep_timeout_ms_ = 0;  // Disable automatic backlight sleep
  } else {
    sleep_timeout_ms_ = std::clamp<uint32_t>(ms, 5000u, 1800000u);
  }
}

uint8_t PowerMgr::dimmedBrightness() const {
  return std::max<uint8_t>(10u, static_cast<uint8_t>(active_brightness_ / 4u));
}

bool PowerMgr::notifyActivity(uint32_t now_ms) {
  last_activity_ms_ = now_ms;
  const bool woke_from_sleep = (display_state_ == DisplayPowerState::Asleep);
  if (display_state_ != DisplayPowerState::Active) {
    applyDisplayState(DisplayPowerState::Active);
  }
  return woke_from_sleep;
}

bool PowerMgr::update(uint32_t now_ms, bool keep_awake) {
  bool changed = false;

  // Avoid polling PMIC over internal I2C while audio is active (ES8311 shares
  // internal I2C on M5StickS3) to guarantee zero I2C bus contention.
  if (!keep_awake && now_ms - last_battery_poll_ms_ >= kBatteryPollIntervalMs) {
    last_battery_poll_ms_ = now_ms;
    if (pollBattery()) {
      changed = true;
    }
  }

  if (keep_awake) {
    last_activity_ms_ = now_ms;
    if (display_state_ != DisplayPowerState::Active) {
      applyDisplayState(DisplayPowerState::Active);
      changed = true;
    }
    return changed;
  }

  const uint32_t idle_ms = idleDurationMs(now_ms);
  DisplayPowerState target = DisplayPowerState::Active;
  if (sleep_timeout_ms_ > 0 && idle_ms >= sleep_timeout_ms_) {
    target = DisplayPowerState::Asleep;
  } else if (idle_ms >= dim_timeout_ms_) {
    target = DisplayPowerState::Dimmed;
  }

  if (target != display_state_) {
    const bool was_awake = isScreenAwake();
    applyDisplayState(target);
    if (was_awake != isScreenAwake()) {
      changed = true;
    }
  }

  return changed;
}

void PowerMgr::setAudioActive(bool active) {
  if (active == audio_locks_held_) {
    return;
  }
  audio_locks_held_ = active;
#if CONFIG_PM_ENABLE
  if (active) {
    if (no_sleep_lock_ != nullptr) esp_pm_lock_acquire(no_sleep_lock_);
    if (cpu_lock_ != nullptr) esp_pm_lock_acquire(cpu_lock_);
  } else {
    if (cpu_lock_ != nullptr) esp_pm_lock_release(cpu_lock_);
    if (no_sleep_lock_ != nullptr) esp_pm_lock_release(no_sleep_lock_);
  }
#endif
}

void PowerMgr::setUiActive(bool active) {
  if (active == ui_boost_held_) {
    return;
  }
  ui_boost_held_ = active;
#if CONFIG_PM_ENABLE
  if (ui_cpu_lock_ != nullptr) {
    if (active) {
      esp_pm_lock_acquire(ui_cpu_lock_);
    } else {
      esp_pm_lock_release(ui_cpu_lock_);
    }
  }
#endif
}

bool PowerMgr::pollBattery() {
  const int32_t raw_level = M5.Power.getBatteryLevel();
  const auto chg_state = M5.Power.isCharging();
  const int32_t raw_mv = M5.Power.getBatteryVoltage();

  const int next_level =
      (raw_level >= 0) ? std::clamp(static_cast<int>(raw_level), 0, 100)
                       : battery_.level_pct;
  const bool next_charging =
      (chg_state == m5::Power_Class::is_charging_t::is_charging);
  const int next_mv = (raw_mv > 0) ? static_cast<int>(raw_mv) : battery_.voltage_mv;

  const bool changed = (std::abs(next_level - battery_.level_pct) >= 1) ||
                       (next_charging != battery_.charging);
  battery_.level_pct = next_level;
  battery_.charging = next_charging;
  battery_.voltage_mv = next_mv;
  return changed;
}

void PowerMgr::applyDisplayState(DisplayPowerState next) {
  const DisplayPowerState prev = display_state_;
  display_state_ = next;

  switch (next) {
    case DisplayPowerState::Active:
      if (prev == DisplayPowerState::Asleep) {
        M5.Display.wakeup();
      }
      M5.Display.setBrightness(active_brightness_);
      ESP_LOGD(kTag, "Display -> Active (brightness=%u)", active_brightness_);
      break;

    case DisplayPowerState::Dimmed:
      if (prev == DisplayPowerState::Asleep) {
        M5.Display.wakeup();
      }
      M5.Display.setBrightness(dimmedBrightness());
      ESP_LOGD(kTag, "Display -> Dimmed (brightness=%u)", dimmedBrightness());
      break;

    case DisplayPowerState::Asleep:
      M5.Display.setBrightness(0);
      M5.Display.sleep();
      ESP_LOGI(kTag, "Display -> Asleep (backlight off, light-sleep ready)");
      break;
  }
}

}  // namespace marvin
