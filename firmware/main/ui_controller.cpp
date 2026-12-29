#include "ui_controller.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"

namespace marvin {

namespace {

constexpr const char* kTag = "marvin_ui";
constexpr const char* kNvsNamespace = "marvin_cfg";

// Dark OLED-inspired RGB565 palette for low display power & crisp contrast.
constexpr uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b) {
  return static_cast<uint16_t>(((static_cast<uint16_t>(r) & 0xF8u) << 8) |
                               ((static_cast<uint16_t>(g) & 0xFCu) << 3) |
                               (static_cast<uint16_t>(b) >> 3));
}

constexpr uint16_t kColBg = rgb565(8, 10, 14);
constexpr uint16_t kColBarBg = rgb565(14, 18, 26);
constexpr uint16_t kColDivider = rgb565(34, 42, 58);
constexpr uint16_t kColSurface = rgb565(18, 24, 36);
constexpr uint16_t kColTextBright = rgb565(240, 245, 252);
constexpr uint16_t kColTextMuted = rgb565(156, 168, 188);
constexpr uint16_t kColCyan = rgb565(56, 189, 248);
constexpr uint16_t kColGreen = rgb565(16, 185, 129);
constexpr uint16_t kColAmber = rgb565(245, 158, 11);
constexpr uint16_t kColRed = rgb565(239, 68, 68);
constexpr uint16_t kColSlate = rgb565(51, 65, 85);
constexpr uint16_t kColSlatePressed = rgb565(71, 85, 105);

std::vector<std::string> wordWrap(const std::string& text, size_t max_chars) {
  std::vector<std::string> lines;
  if (text.empty() || max_chars == 0) return lines;

  size_t pos = 0;
  while (pos < text.size()) {
    size_t nl = text.find('\n', pos);
    std::string para =
        (nl == std::string::npos) ? text.substr(pos) : text.substr(pos, nl - pos);
    pos = (nl == std::string::npos) ? text.size() : nl + 1;

    if (para.empty()) {
      lines.emplace_back("");
      continue;
    }

    size_t start = 0;
    while (start < para.size()) {
      while (start < para.size() && para[start] == ' ') ++start;
      if (start >= para.size()) break;

      if (para.size() - start <= max_chars) {
        lines.push_back(para.substr(start));
        break;
      }

      size_t split = para.rfind(' ', start + max_chars);
      if (split == std::string::npos || split <= start) {
        split = start + max_chars;
      }
      lines.push_back(para.substr(start, split - start));
      start = split;
    }
  }
  return lines;
}

std::string truncateText(const std::string& text, size_t max_chars) {
  if (text.size() <= max_chars) return text;
  if (max_chars <= 3) return text.substr(0, max_chars);
  return text.substr(0, max_chars - 3) + "...";
}

}  // namespace

bool UiController::init(faces::FaceManager& face_manager,
                        UiCallbacks callbacks) {
  face_manager_ = &face_manager;
  callbacks_ = std::move(callbacks);
  rotation_ = static_cast<uint8_t>(M5.Display.getRotation());

  const int dw = static_cast<int>(M5.Display.width());
  const int dh = static_cast<int>(M5.Display.height());
  return resize((dw > 0) ? dw : 320, (dh > 0) ? dh : 240);
}

bool UiController::setRotation(uint8_t rot) {
  rot &= 3u;
  if (canvases_ready_ && rot == rotation_) {
    return true;
  }
  M5.Display.setRotation(rot);
  rotation_ = rot;
  const int dw = static_cast<int>(M5.Display.width());
  const int dh = static_cast<int>(M5.Display.height());
  return resize((dw > 0) ? dw : screen_w_, (dh > 0) ? dh : screen_h_);
}

bool UiController::resize(int w, int h) {
  if (canvases_ready_ && w == screen_w_ && h == screen_h_) {
    return true;
  }

  // Explicitly release previous sprites before recreating to avoid PSRAM leaks.
  if (canvases_ready_) {
    face_compact_.deleteSprite();
    face_full_.deleteSprite();
    frame_.deleteSprite();
    canvases_ready_ = false;
  }

  screen_w_ = w;
  screen_h_ = h;

  if (isNarrowPortrait()) {
    // M5StickS3 portrait (135x240)
    status_bar_h_ = 22;
    face_full_h_ = screen_h_ - status_bar_h_;  // 218
    review_face_h_ = 44;
    review_btn_h_ = 26;
    review_btn_y_ = screen_h_ - review_btn_h_ - 3;     // 211
    card_top_y_ = status_bar_h_ + review_face_h_ + 2;  // 68
    card_bottom_y_ = review_btn_y_ - 3;                // 208
    card_height_ = std::max(40, card_bottom_y_ - card_top_y_);
    theme_btn_x0_ = screen_w_ - 96;
    theme_btn_x1_ = screen_w_ - 76;
    mute_btn_x0_ = screen_w_ - 75;
    mute_btn_x1_ = screen_w_ - 54;
  } else if (screen_h_ < 180) {
    // M5StickS3 landscape (240x135)
    status_bar_h_ = 20;
    face_full_h_ = screen_h_ - status_bar_h_;  // 115
    review_face_h_ = 36;
    review_btn_h_ = 22;
    review_btn_y_ = screen_h_ - review_btn_h_ - 2;     // 111
    card_top_y_ = status_bar_h_ + review_face_h_ + 2;  // 58
    card_bottom_y_ = review_btn_y_ - 2;                // 109
    card_height_ = std::max(24, card_bottom_y_ - card_top_y_);
    theme_btn_x0_ = screen_w_ - 110;
    theme_btn_x1_ = screen_w_ - 88;
    mute_btn_x0_ = screen_w_ - 87;
    mute_btn_x1_ = screen_w_ - 64;
  } else {
    // M5Stack CoreS3 (320x240 landscape or 240x320 portrait)
    status_bar_h_ = 28;
    face_full_h_ = screen_h_ - status_bar_h_;
    review_face_h_ = 64;
    review_btn_h_ = 38;
    review_btn_y_ = screen_h_ - review_btn_h_ - 4;
    card_top_y_ = status_bar_h_ + review_face_h_ + 2;
    card_bottom_y_ = review_btn_y_ - 4;
    card_height_ = std::max(40, card_bottom_y_ - card_top_y_);
    theme_btn_x0_ = screen_w_ - 138;
    theme_btn_x1_ = screen_w_ - 104;
    mute_btn_x0_ = screen_w_ - 103;
    mute_btn_x1_ = screen_w_ - 70;
  }

  frame_.setColorDepth(16);
  frame_.setPsram(true);
  bool ok = frame_.createSprite(screen_w_, screen_h_) != nullptr;

  face_full_.setColorDepth(16);
  face_full_.setPsram(true);
  ok = ok && (face_full_.createSprite(screen_w_, face_full_h_) != nullptr);

  face_compact_.setColorDepth(16);
  face_compact_.setPsram(true);
  ok = ok && (face_compact_.createSprite(screen_w_, review_face_h_) != nullptr);

  canvases_ready_ = ok;
  if (!ok) {
    ESP_LOGE(kTag, "Failed to allocate M5Canvas sprites (%dx%d)", screen_w_,
             screen_h_);
    return false;
  }

  // Re-flow any active review card text for the new screen width/height.
  review_scroll_y_ = 0;
  if (active_review_.has_value()) {
    rebuildWrappedReviewLines();
  }

  ESP_LOGI(kTag, "Double-buffered %dx%d UI ready (rot=%u, portrait=%d, compact=%d)",
           screen_w_, screen_h_, static_cast<unsigned>(rotation_),
           isNarrowPortrait() ? 1 : 0, isCompactScreen() ? 1 : 0);
  return true;
}

bool UiController::loadSettingsFromNvs(faces::FaceTheme& out_theme,
                                       bool& out_muted) {
  DeviceSettings ds{};
  const bool ok = loadDeviceSettingsFromNvs(ds);
  out_theme = ds.theme;
  out_muted = ds.muted;
  return ok;
}

bool UiController::loadDeviceSettingsFromNvs(DeviceSettings& out) {
  nvs_handle_t handle = 0;
  esp_err_t err = nvs_open(kNvsNamespace, NVS_READONLY, &handle);
  if (err != ESP_OK) {
    return false;
  }

  uint8_t u8 = 0;
  uint16_t u16 = 0;
  if (nvs_get_u8(handle, "theme", &u8) == ESP_OK && u8 <= 3) {
    out.theme = static_cast<faces::FaceTheme>(u8);
  }
  if (nvs_get_u8(handle, "muted", &u8) == ESP_OK) {
    out.muted = (u8 != 0);
  }
  if (nvs_get_u8(handle, "volume", &u8) == ESP_OK) {
    out.volume = u8;
  }
  if (nvs_get_u8(handle, "bright", &u8) == ESP_OK) {
    out.brightness = std::max<uint8_t>(10u, u8);
  }
  if (nvs_get_u16(handle, "dim_s", &u16) == ESP_OK) {
    out.dim_timeout_s = std::clamp<uint16_t>(u16, 5u, 600u);
  }
  if (nvs_get_u16(handle, "sleep_s", &u16) == ESP_OK) {
    out.sleep_timeout_s = std::clamp<uint16_t>(u16, 0u, 1800u);
  }
  if (nvs_get_u8(handle, "autorot", &u8) == ESP_OK) {
    out.auto_rotate = (u8 != 0);
  }
  if (nvs_get_u8(handle, "rot", &u8) == ESP_OK && u8 <= 3) {
    out.rotation = u8;
  }
  if (nvs_get_u16(handle, "vad_ms", &u16) == ESP_OK) {
    out.vad_silence_ms = std::clamp<uint16_t>(u16, 500u, 4000u);
  }

  nvs_close(handle);
  muted_ = out.muted;
  ESP_LOGI(kTag,
           "Loaded NVS settings: theme=%s muted=%d vol=%u bright=%u dim=%us sleep=%us autorot=%d rot=%u vad=%ums",
           faces::FaceManager::themeName(out.theme), out.muted ? 1 : 0,
           static_cast<unsigned>(out.volume),
           static_cast<unsigned>(out.brightness),
           static_cast<unsigned>(out.dim_timeout_s),
           static_cast<unsigned>(out.sleep_timeout_s),
           out.auto_rotate ? 1 : 0, static_cast<unsigned>(out.rotation),
           static_cast<unsigned>(out.vad_silence_ms));
  return true;
}

void UiController::saveDeviceSettingsToNvs(const DeviceSettings& settings) {
  nvs_handle_t handle = 0;
  if (nvs_open(kNvsNamespace, NVS_READWRITE, &handle) == ESP_OK) {
    nvs_set_u8(handle, "theme", static_cast<uint8_t>(settings.theme));
    nvs_set_u8(handle, "muted", settings.muted ? 1 : 0);
    nvs_set_u8(handle, "volume", settings.volume);
    nvs_set_u8(handle, "bright", settings.brightness);
    nvs_set_u16(handle, "dim_s", settings.dim_timeout_s);
    nvs_set_u16(handle, "sleep_s", settings.sleep_timeout_s);
    nvs_set_u8(handle, "autorot", settings.auto_rotate ? 1 : 0);
    nvs_set_u8(handle, "rot", settings.rotation & 3u);
    nvs_set_u16(handle, "vad_ms", settings.vad_silence_ms);
    nvs_commit(handle);
    nvs_close(handle);
  }
}

void UiController::saveThemeToNvs(faces::FaceTheme theme) {
  nvs_handle_t handle = 0;
  if (nvs_open(kNvsNamespace, NVS_READWRITE, &handle) == ESP_OK) {
    nvs_set_u8(handle, "theme", static_cast<uint8_t>(theme));
    nvs_commit(handle);
    nvs_close(handle);
  }
}

void UiController::saveMuteToNvs(bool muted) {
  nvs_handle_t handle = 0;
  if (nvs_open(kNvsNamespace, NVS_READWRITE, &handle) == ESP_OK) {
    nvs_set_u8(handle, "muted", muted ? 1 : 0);
    nvs_commit(handle);
    nvs_close(handle);
  }
}

void UiController::setStatusText(const std::string& status,
                                 const std::string& task) {
  if (!status.empty()) {
    status_text_ = status;
  }
  task_text_ = task;
}

void UiController::setToast(const std::string& text, uint32_t now_ms,
                            uint32_t duration_ms) {
  toast_text_ = text;
  toast_until_ms_ = now_ms + duration_ms;
}

void UiController::setMuted(bool muted) {
  muted_ = muted;
}

void UiController::toggleMute(uint32_t now_ms) {
  muted_ = !muted_;
  saveMuteToNvs(muted_);
  setToast(muted_ ? "Speaker muted" : "Speaker unmuted", now_ms, 1800);
  if (callbacks_.on_mute_changed) {
    callbacks_.on_mute_changed(muted_);
  }
}

void UiController::setTheme(faces::FaceTheme theme, bool persist_nvs,
                            bool emit_callback) {
  if (face_manager_ == nullptr) return;
  face_manager_->setTheme(theme);
  if (persist_nvs) {
    saveThemeToNvs(theme);
  }
  if (emit_callback && callbacks_.on_theme_changed) {
    callbacks_.on_theme_changed(theme);
  }
}

void UiController::cycleTheme(int delta, uint32_t now_ms) {
  if (face_manager_ == nullptr) return;
  faces::FaceTheme next =
      (delta >= 0) ? face_manager_->nextTheme() : face_manager_->prevTheme();
  saveThemeToNvs(next);
  setToast(std::string("Theme: ") + faces::FaceManager::themeName(next),
           now_ms, 2000);
  if (callbacks_.on_theme_changed) {
    callbacks_.on_theme_changed(next);
  }
}

void UiController::showReviewCard(const ReviewCard& card) {
  active_review_ = card;
  review_scroll_y_ = 0;
  pressed_review_btn_ = -1;
  rebuildWrappedReviewLines();
}

void UiController::clearReviewCard(const std::string& id) {
  if (!active_review_.has_value()) return;
  if (id.empty() || active_review_->id == id) {
    active_review_.reset();
    wrapped_title_lines_.clear();
    wrapped_summary_lines_.clear();
    review_scroll_y_ = 0;
    review_max_scroll_y_ = 0;
    pressed_review_btn_ = -1;
  }
}

void UiController::triggerReviewAction(const char* action) {
  if (!active_review_.has_value() || action == nullptr) return;
  const ReviewCard card = *active_review_;
  if (std::string(action) != "speak") {
    clearReviewCard(card.id);
  }
  if (callbacks_.on_review_action) {
    callbacks_.on_review_action(card, action);
  }
}

void UiController::rebuildWrappedReviewLines() {
  wrapped_title_lines_.clear();
  wrapped_summary_lines_.clear();
  review_max_scroll_y_ = 0;
  if (!active_review_.has_value()) return;

  size_t title_chars = 34;
  size_t summary_chars = 44;
  if (isNarrowPortrait()) {
    title_chars = 18;
    summary_chars = 19;
  } else if (screen_h_ < 180) {
    title_chars = 32;
    summary_chars = 34;
  }

  const int title_step = isCompactScreen() ? 11 : 17;
  const int summary_step = isCompactScreen() ? 10 : 13;

  wrapped_title_lines_ = wordWrap(active_review_->title, title_chars);
  wrapped_summary_lines_ = wordWrap(active_review_->summary, summary_chars);

  const int title_h = static_cast<int>(wrapped_title_lines_.size()) * title_step;
  const int summary_h =
      static_cast<int>(wrapped_summary_lines_.size()) * summary_step;
  const int content_h = 6 + title_h + 4 + summary_h + 6;
  review_max_scroll_y_ = std::max(0, content_h - card_height_);
}

int UiController::hitTestReviewButton(int x, int y) const {
  if (y < review_btn_y_ - 4 || y > screen_h_) return -1;
  const int third = screen_w_ / 3;
  if (x < third) return 0;      // [Continue]
  if (x < third * 2) return 1;  // [Speak]
  return 2;                     // [Dismiss]
}

bool UiController::handleTouch(const m5::touch_detail_t& touch,
                               uint32_t now_ms) {
  if (touch.wasPressed()) {
    touch_down_ = true;
    start_x_ = touch.x;
    start_y_ = touch.y;
    last_x_ = touch.x;
    last_y_ = touch.y;
    touch_start_ms_ = now_ms;
    last_touch_ms_ = now_ms;
    dragging_scroll_ = false;
    pressed_review_btn_ =
        active_review_.has_value() ? hitTestReviewButton(touch.x, touch.y) : -1;
    return true;
  }

  if (touch_down_ && touch.isPressed()) {
    last_touch_ms_ = now_ms;
    const int dy = touch.y - last_y_;
    last_x_ = touch.x;
    last_y_ = touch.y;

    if (active_review_.has_value() && start_y_ >= card_top_y_ &&
        start_y_ <= card_bottom_y_ && review_max_scroll_y_ > 0) {
      if (std::abs(touch.y - start_y_) > 8) {
        dragging_scroll_ = true;
        review_scroll_y_ =
            std::clamp(review_scroll_y_ - dy, 0, review_max_scroll_y_);
      }
    }
    return true;
  }

  if (touch_down_ && touch.wasReleased()) {
    touch_down_ = false;
    last_touch_ms_ = now_ms;

    const int dx = last_x_ - start_x_;
    const int dy = last_y_ - start_y_;
    const int abs_dx = std::abs(dx);
    const int abs_dy = std::abs(dy);
    const uint32_t elapsed = now_ms - touch_start_ms_;
    const int btn_on_press = pressed_review_btn_;
    pressed_review_btn_ = -1;

    if (start_y_ <= status_bar_h_ + 6 && abs_dx < 24 && abs_dy < 24) {
      if (start_x_ >= theme_btn_x0_ && start_x_ <= theme_btn_x1_) {
        cycleTheme(+1, now_ms);
        return true;
      }
      if (start_x_ >= mute_btn_x0_ && start_x_ <= mute_btn_x1_) {
        toggleMute(now_ms);
        return true;
      }
    }

    if (active_review_.has_value()) {
      if (dragging_scroll_) {
        dragging_scroll_ = false;
        return true;
      }

      const int btn_on_release = hitTestReviewButton(last_x_, last_y_);
      if (btn_on_press >= 0 && btn_on_press == btn_on_release) {
        if (btn_on_press == 0) {
          triggerReviewAction("continue");
        } else if (btn_on_press == 1) {
          triggerReviewAction("speak");
        } else if (btn_on_press == 2) {
          triggerReviewAction("dismiss");
        }
        return true;
      }

      if (start_y_ >= status_bar_h_ &&
          start_y_ <= status_bar_h_ + review_face_h_ &&
          abs_dx >= 55 && abs_dx > abs_dy * 1.4f && elapsed < 700) {
        cycleTheme((dx < 0) ? +1 : -1, now_ms);
        return true;
      }

      return true;
    }

    if (abs_dx >= 55 && abs_dx > abs_dy * 1.4f && elapsed < 700) {
      cycleTheme((dx < 0) ? +1 : -1, now_ms);
      return true;
    }

    if (start_y_ >= status_bar_h_ && abs_dx < 28 && abs_dy < 28) {
      if (callbacks_.on_face_tap) {
        callbacks_.on_face_tap();
      }
      return true;
    }

    return true;
  }

  return false;
}

void UiController::render(const UiRenderContext& ctx) {
  if (!canvases_ready_ || face_manager_ == nullptr) {
    return;
  }

  frame_.fillScreen(kColBg);

  faces::FaceState fstate{};
  fstate.expression = ctx.expression;
  fstate.audio_level = ctx.audio_level;
  fstate.battery_pct = static_cast<float>(ctx.battery_pct);
  fstate.ble_connected = ctx.ble_connected;
  fstate.muted = ctx.muted;
  fstate.now_ms = ctx.now_ms;

  if (active_review_.has_value()) {
    fstate.compact_mode = true;
    face_manager_->render(face_compact_, fstate);
    face_compact_.pushSprite(0, status_bar_h_);
    drawReviewCardOverlay(ctx);
  } else {
    fstate.compact_mode = false;
    face_manager_->render(face_full_, fstate);
    face_full_.pushSprite(0, status_bar_h_);
    drawFaceViewOverlay(ctx);
  }

  drawStatusBar(ctx);
  drawToastBanner(ctx.now_ms);

  frame_.pushSprite(0, 0);
}

void UiController::drawStatusBar(const UiRenderContext& ctx) {
  frame_.fillRect(0, 0, screen_w_, status_bar_h_, kColBarBg);
  frame_.drawFastHLine(0, status_bar_h_ - 1, screen_w_, kColDivider);

  const int icon_y = (status_bar_h_ - 14) / 2;

  // BLE status rune (left)
  drawBleIcon(isNarrowPortrait() ? 5 : 8, icon_y, ctx.ble_connected, ctx.now_ms);

  // Current task or status label
  const std::string& raw_label = !task_text_.empty() ? task_text_ : status_text_;
  const size_t max_chars =
      isNarrowPortrait() ? 9 : (isCompactScreen() ? 16 : 22);
  const std::string label = truncateText(raw_label, max_chars);
  frame_.setFont(isCompactScreen()
                     ? static_cast<const lgfx::IFont*>(&fonts::Font0)
                     : static_cast<const lgfx::IFont*>(&fonts::Font2));
  frame_.setTextDatum(textdatum_t::middle_left);
  frame_.setTextColor(ctx.ble_connected ? kColTextBright : kColTextMuted,
                      kColBarBg);
  frame_.drawString(label.c_str(), isNarrowPortrait() ? 18 : 22,
                    status_bar_h_ / 2);

  // Right-aligned widgets
  if (isNarrowPortrait()) {
    const int bat_x = screen_w_ - 54;
    if (ctx.muted) {
      drawMuteIcon(bat_x - 20, icon_y, true);
    }
    drawBatteryWidget(bat_x, icon_y, ctx.battery_pct, ctx.charging);
  } else {
    const int bat_x = screen_w_ - 62;
    const int mute_x = bat_x - 28;
    const int theme_x = mute_x - 24;
    if (!isCompactScreen()) {
      drawThemeIcon(theme_x, icon_y);
    }
    drawMuteIcon(mute_x, icon_y, ctx.muted);
    drawBatteryWidget(bat_x, icon_y, ctx.battery_pct, ctx.charging);
  }
}

void UiController::drawBleIcon(int x, int y, bool connected, uint32_t now_ms) {
  uint16_t col = kColCyan;
  if (!connected) {
    const bool dim = ((now_ms / 700) % 2) == 0;
    col = dim ? rgb565(72, 82, 98) : rgb565(120, 134, 156);
  }
  const int cx = x + 4;
  frame_.drawLine(cx, y, cx, y + 12, col);
  frame_.drawLine(cx, y, cx + 4, y + 3, col);
  frame_.drawLine(cx + 4, y + 3, cx - 3, y + 9, col);
  frame_.drawLine(cx - 3, y + 3, cx + 4, y + 9, col);
  frame_.drawLine(cx + 4, y + 9, cx, y + 12, col);
}

void UiController::drawThemeIcon(int x, int y) {
  frame_.fillRoundRect(x, y, 6, 6, 1, kColCyan);
  frame_.fillRoundRect(x + 8, y, 6, 6, 1, kColGreen);
  frame_.fillRoundRect(x, y + 8, 6, 6, 1, kColAmber);
  frame_.fillRoundRect(x + 8, y + 8, 6, 6, 1, rgb565(167, 139, 250));
}

void UiController::drawMuteIcon(int x, int y, bool muted) {
  const uint16_t col = muted ? kColRed : kColTextMuted;
  frame_.fillRect(x, y + 4, 4, 6, col);
  frame_.fillTriangle(x + 4, y + 4, x + 9, y + 1, x + 9, y + 13, col);
  frame_.fillTriangle(x + 4, y + 4, x + 4, y + 10, x + 9, y + 13, col);

  if (muted) {
    frame_.drawLine(x + 11, y + 3, x + 16, y + 11, kColRed);
    frame_.drawLine(x + 16, y + 3, x + 11, y + 11, kColRed);
  } else {
    frame_.drawLine(x + 12, y + 4, x + 14, y + 7, kColCyan);
    frame_.drawLine(x + 14, y + 7, x + 12, y + 10, kColCyan);
  }
}

void UiController::drawBatteryWidget(int x, int y, int pct, bool charging) {
  const int clamped = std::clamp(pct, 0, 100);
  uint16_t fill_col = kColGreen;
  if (charging) {
    fill_col = kColCyan;
  } else if (clamped <= 20) {
    fill_col = kColRed;
  } else if (clamped <= 40) {
    fill_col = kColAmber;
  }

  const int shell_w = isNarrowPortrait() ? 18 : 22;
  const int inner_max = shell_w - 4;

  frame_.drawRoundRect(x, y + 1, shell_w, 12, 2, kColTextMuted);
  frame_.fillRect(x + shell_w, y + 4, 2, 6, kColTextMuted);

  const int inner_w = (inner_max * clamped) / 100;
  if (inner_w > 0) {
    frame_.fillRect(x + 2, y + 3, inner_w, 8, fill_col);
  }

  if (charging) {
    const int bx = x + shell_w / 2;
    frame_.drawLine(bx + 1, y + 3, bx - 2, y + 7, kColTextBright);
    frame_.drawLine(bx - 2, y + 7, bx + 2, y + 7, kColTextBright);
    frame_.drawLine(bx + 2, y + 7, bx - 1, y + 11, kColTextBright);
  }

  char buf[8];
  std::snprintf(buf, sizeof(buf), "%d%%", clamped);
  frame_.setFont(&fonts::Font0);
  frame_.setTextDatum(textdatum_t::middle_left);
  frame_.setTextColor(kColTextBright, kColBarBg);
  frame_.drawString(buf, x + shell_w + 5, y + 7);
}

void UiController::drawFaceViewOverlay(const UiRenderContext& ctx) {
  if (ctx.is_recording) {
    const int pill_w =
        isNarrowPortrait() ? 116 : (isCompactScreen() ? 148 : 184);
    const int pill_h = isCompactScreen() ? 18 : 22;
    const int px = (screen_w_ - pill_w) / 2;
    const int py = screen_h_ - pill_h - 5;
    frame_.fillRoundRect(px, py, pill_w, pill_h, pill_h / 2, rgb565(32, 14, 18));
    frame_.drawRoundRect(px, py, pill_w, pill_h, pill_h / 2, kColRed);
    const bool pulse = ((ctx.now_ms / 350) % 2) == 0;
    frame_.fillCircle(px + 12, py + pill_h / 2, pulse ? 4 : 3, kColRed);
    frame_.setFont(&fonts::Font0);
    frame_.setTextDatum(textdatum_t::middle_center);
    frame_.setTextColor(kColTextBright);
    frame_.drawString(isCompactScreen() ? "Listening..." : "Listening... tap to stop",
                      screen_w_ / 2 + 6, py + pill_h / 2);
  } else if (ctx.is_speaking) {
    const int pill_w = 100;
    const int pill_h = isCompactScreen() ? 16 : 20;
    const int px = (screen_w_ - pill_w) / 2;
    const int py = screen_h_ - pill_h - 5;
    frame_.fillRoundRect(px, py, pill_w, pill_h, pill_h / 2, rgb565(12, 26, 38));
    frame_.drawRoundRect(px, py, pill_w, pill_h, pill_h / 2, kColCyan);
    frame_.setFont(&fonts::Font0);
    frame_.setTextDatum(textdatum_t::middle_center);
    frame_.setTextColor(kColCyan);
    frame_.drawString("Speaking...", screen_w_ / 2, py + pill_h / 2);
  }
}

void UiController::drawReviewCardOverlay(const UiRenderContext& ctx) {
  if (!active_review_.has_value()) return;

  frame_.drawFastHLine(0, status_bar_h_ + review_face_h_, screen_w_, kColDivider);

  const int margin = isCompactScreen() ? 4 : 6;
  frame_.fillRoundRect(margin, card_top_y_, screen_w_ - margin * 2, card_height_,
                       6, kColSurface);
  frame_.fillRoundRect(margin, card_top_y_, 4, card_height_, 2, kColAmber);
  frame_.drawRoundRect(margin, card_top_y_, screen_w_ - margin * 2, card_height_,
                       6, kColDivider);

  frame_.setClipRect(margin + 7, card_top_y_ + 2, screen_w_ - margin * 2 - 12,
                     card_height_ - 4);

  const int title_step = isCompactScreen() ? 11 : 17;
  const int summary_step = isCompactScreen() ? 10 : 13;

  int y = card_top_y_ + 4 - review_scroll_y_;
  frame_.setFont(isCompactScreen()
                     ? static_cast<const lgfx::IFont*>(&fonts::Font0)
                     : static_cast<const lgfx::IFont*>(&fonts::Font2));
  frame_.setTextDatum(textdatum_t::top_left);
  frame_.setTextColor(kColTextBright);
  for (const auto& line : wrapped_title_lines_) {
    if (y + title_step >= card_top_y_ && y <= card_bottom_y_) {
      frame_.drawString(line.c_str(), margin + 9, y);
    }
    y += title_step;
  }

  y += isCompactScreen() ? 2 : 4;
  frame_.setFont(&fonts::Font0);
  frame_.setTextColor(kColTextMuted);
  for (const auto& line : wrapped_summary_lines_) {
    if (y + summary_step >= card_top_y_ && y <= card_bottom_y_) {
      frame_.drawString(line.c_str(), margin + 9, y);
    }
    y += summary_step;
  }

  frame_.clearClipRect();

  if (review_max_scroll_y_ > 0) {
    const int track_x = screen_w_ - margin - 5;
    const int track_y = card_top_y_ + 4;
    const int track_h = card_height_ - 8;
    const int thumb_h = std::max(10, (track_h * card_height_) /
                                         (card_height_ + review_max_scroll_y_));
    const int thumb_y =
        track_y + ((track_h - thumb_h) * review_scroll_y_) / review_max_scroll_y_;
    frame_.fillRoundRect(track_x, track_y, 3, track_h, 1, kColDivider);
    frame_.fillRoundRect(track_x, thumb_y, 3, thumb_h, 1, kColAmber);
  }

  // Bottom 3 action buttons: [Continue] [Speak] [Dismiss]
  const int gap = isNarrowPortrait() ? 3 : (isCompactScreen() ? 4 : 7);
  const int btn_w = (screen_w_ - margin * 2 - gap * 2) / 3;
  const char* lbl0 = isNarrowPortrait()
                         ? "A:Ok"
                         : (isCompactScreen() ? "A:Cont" : "Continue");
  const char* lbl1 = ctx.is_recording
                         ? "Stop"
                         : (isNarrowPortrait()
                                ? "B:Spk"
                                : (isCompactScreen() ? "B:Spk" : "Speak"));
  const char* lbl2 = isNarrowPortrait()
                         ? "Hold"
                         : (isCompactScreen() ? "Hold:X" : "Dismiss");

  struct BtnSpec {
    int x;
    const char* label;
    uint16_t fill;
    uint16_t border;
  };
  const BtnSpec btns[3] = {
      {margin, lbl0,
       (pressed_review_btn_ == 0) ? rgb565(22, 210, 148) : rgb565(12, 92, 68),
       kColGreen},
      {margin + btn_w + gap, lbl1,
       (pressed_review_btn_ == 1)
           ? rgb565(56, 189, 248)
           : (ctx.is_recording ? rgb565(140, 28, 36) : rgb565(12, 74, 110)),
       ctx.is_recording ? kColRed : kColCyan},
      {margin + (btn_w + gap) * 2, lbl2,
       (pressed_review_btn_ == 2) ? kColSlatePressed : kColSlate,
       rgb565(100, 116, 139)},
  };

  frame_.setFont(isCompactScreen()
                     ? static_cast<const lgfx::IFont*>(&fonts::Font0)
                     : static_cast<const lgfx::IFont*>(&fonts::Font2));
  frame_.setTextDatum(textdatum_t::middle_center);
  for (const auto& b : btns) {
    frame_.fillRoundRect(b.x, review_btn_y_, btn_w, review_btn_h_, 6, b.fill);
    frame_.drawRoundRect(b.x, review_btn_y_, btn_w, review_btn_h_, 6, b.border);
    frame_.setTextColor(kColTextBright);
    frame_.drawString(b.label, b.x + btn_w / 2, review_btn_y_ + review_btn_h_ / 2);
  }
}

void UiController::drawToastBanner(uint32_t now_ms) {
  if (!hasActiveToast(now_ms)) return;

  const size_t max_chars =
      isNarrowPortrait() ? 18 : (isCompactScreen() ? 28 : 34);
  const std::string msg = truncateText(toast_text_, max_chars);
  const int w = std::min(screen_w_ - 12,
                         static_cast<int>(msg.size()) * 6 + 18);
  const int h = isCompactScreen() ? 18 : 24;
  const int x = (screen_w_ - w) / 2;
  const int y = status_bar_h_ + 6;

  frame_.fillRoundRect(x, y, w, h, 7, rgb565(22, 30, 44));
  frame_.drawRoundRect(x, y, w, h, 7, kColCyan);
  frame_.setFont(&fonts::Font0);
  frame_.setTextDatum(textdatum_t::middle_center);
  frame_.setTextColor(kColTextBright);
  frame_.drawString(msg.c_str(), screen_w_ / 2, y + h / 2);
}

}  // namespace marvin
