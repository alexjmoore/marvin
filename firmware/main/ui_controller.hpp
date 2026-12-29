#pragma once

#include <M5Unified.h>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

#include "faces/face_manager.hpp"
#include "faces/face_types.hpp"

namespace marvin {

struct DeviceSettings {
  faces::FaceTheme theme = faces::FaceTheme::CyberBot;
  bool muted = false;
  uint8_t volume = 152;
  uint8_t brightness = 200;
  uint16_t dim_timeout_s = 20;
  uint16_t sleep_timeout_s = 60;
  bool auto_rotate = true;
  uint8_t rotation = 1;
  uint16_t vad_silence_ms = 1200;
};

struct ReviewCard {
  std::string id;
  std::string conversation_id;
  std::string title;
  std::string summary;
  std::vector<std::string> actions;
  bool speak = false;
};

struct UiCallbacks {
  std::function<void()> on_face_tap;
  std::function<void(faces::FaceTheme theme)> on_theme_changed;
  std::function<void(bool muted)> on_mute_changed;
  std::function<void(const ReviewCard& card, const char* action)> on_review_action;
};

struct UiRenderContext {
  faces::Expression expression = faces::Expression::Idle;
  float audio_level = 0.0f;
  int battery_pct = 100;
  bool charging = false;
  bool ble_connected = false;
  bool muted = false;
  bool is_recording = false;
  bool is_speaking = false;
  uint32_t now_ms = 0;
};

class UiController {
 public:
  UiController() = default;
  ~UiController() = default;

  UiController(const UiController&) = delete;
  UiController& operator=(const UiController&) = delete;

  bool init(faces::FaceManager& face_manager, UiCallbacks callbacks);

  // Dynamically updates display rotation (0..3) and recreates double-buffered
  // PSRAM canvases + layout metrics without leaks or fragmentation.
  bool setRotation(uint8_t rot);
  bool resize(int w, int h);
  uint8_t rotation() const { return rotation_; }

  // NVS settings persistence ("marvin_cfg": all device settings).
  bool loadSettingsFromNvs(faces::FaceTheme& out_theme, bool& out_muted);
  bool loadDeviceSettingsFromNvs(DeviceSettings& out);
  void saveDeviceSettingsToNvs(const DeviceSettings& settings);
  void saveThemeToNvs(faces::FaceTheme theme);
  void saveMuteToNvs(bool muted);

  void setStatusText(const std::string& status, const std::string& task = "");
  void setToast(const std::string& text, uint32_t now_ms,
                uint32_t duration_ms = 3200);
  void setMuted(bool muted);
  void toggleMute(uint32_t now_ms);
  void setTheme(faces::FaceTheme theme, bool persist_nvs, bool emit_callback);
  void cycleTheme(int delta, uint32_t now_ms);

  void showReviewCard(const ReviewCard& card);
  void clearReviewCard(const std::string& id = "");
  bool hasReviewCard() const { return active_review_.has_value(); }
  const std::optional<ReviewCard>& activeReview() const { return active_review_; }
  void triggerReviewAction(const char* action);

  bool hasActiveToast(uint32_t now_ms) const {
    return !toast_text_.empty() && now_ms < toast_until_ms_;
  }
  uint32_t lastTouchMs() const { return last_touch_ms_; }
  void markInteraction(uint32_t now_ms) { last_touch_ms_ = now_ms; }

  // Processes touch input from M5.Touch.getDetail(). Returns true if any touch
  // activity occurred.
  bool handleTouch(const m5::touch_detail_t& touch, uint32_t now_ms);

  // Renders full double-buffered frame (CoreS3 320x240, StickS3 240x135
  // landscape, or StickS3 135x240 portrait) and pushes to M5.Display.
  void render(const UiRenderContext& ctx);

 private:
  bool isCompactScreen() const { return screen_h_ < 180 || screen_w_ < 180; }
  bool isNarrowPortrait() const { return screen_w_ < 180; }

  void drawStatusBar(const UiRenderContext& ctx);
  void drawBleIcon(int x, int y, bool connected, uint32_t now_ms);
  void drawThemeIcon(int x, int y);
  void drawMuteIcon(int x, int y, bool muted);
  void drawBatteryWidget(int x, int y, int pct, bool charging);

  void drawFaceViewOverlay(const UiRenderContext& ctx);
  void drawReviewCardOverlay(const UiRenderContext& ctx);
  void drawToastBanner(uint32_t now_ms);

  void rebuildWrappedReviewLines();
  int hitTestReviewButton(int x, int y) const;

  faces::FaceManager* face_manager_ = nullptr;
  UiCallbacks callbacks_{};

  uint8_t rotation_ = 1;
  int screen_w_ = 320;
  int screen_h_ = 240;
  int status_bar_h_ = 28;
  int face_full_h_ = 212;
  int review_face_h_ = 64;
  int review_btn_y_ = 198;
  int review_btn_h_ = 38;
  int card_top_y_ = 94;
  int card_bottom_y_ = 194;
  int card_height_ = 100;
  int theme_btn_x0_ = 182;
  int theme_btn_x1_ = 216;
  int mute_btn_x0_ = 217;
  int mute_btn_x1_ = 250;

  M5Canvas frame_{&M5.Display};
  M5Canvas face_full_{&frame_};
  M5Canvas face_compact_{&frame_};
  bool canvases_ready_ = false;

  bool muted_ = false;
  std::string status_text_ = "Ready";
  std::string task_text_;
  std::string toast_text_;
  uint32_t toast_until_ms_ = 0;

  std::optional<ReviewCard> active_review_;
  std::vector<std::string> wrapped_title_lines_;
  std::vector<std::string> wrapped_summary_lines_;
  int review_scroll_y_ = 0;
  int review_max_scroll_y_ = 0;

  // Touch gesture state
  bool touch_down_ = false;
  int start_x_ = 0;
  int start_y_ = 0;
  int last_x_ = 0;
  int last_y_ = 0;
  uint32_t touch_start_ms_ = 0;
  uint32_t last_touch_ms_ = 0;
  bool dragging_scroll_ = false;
  int pressed_review_btn_ = -1;
};

}  // namespace marvin
