#pragma once

#include "face_types.hpp"

namespace marvin::faces {

class CyberBotFace final : public detail::FaceRenderer {
 public:
  void reset() override;
  void render(M5Canvas& canvas, const FaceState& state, float dt_sec,
              float smooth_audio) override;

 private:
  // Smoothly interpolated animation parameters (zero heap allocation).
  float eye_open_l_ = 1.0f;
  float eye_open_r_ = 1.0f;
  float eye_scale_ = 1.0f;
  float gaze_x_ = 0.0f;
  float gaze_y_ = 0.0f;
  float brow_slant_l_ = 0.0f;  // + = angry/focused inward slant, - = concerned/sad
  float brow_slant_r_ = 0.0f;
  float brow_raise_r_ = 0.0f;  // raised right brow for review_needed / thinking
  float mouth_open_ = 0.0f;
  float mouth_smile_ = 0.4f;
  float color_r_ = 0.0f;
  float color_g_ = 232.0f;
  float color_b_ = 255.0f;

  // Autonomous blink & micro-glance timers.
  float blink_timer_ = 2.8f;
  float blink_phase_ = 0.0f;  // >0 while actively blinking
  bool double_blink_ = false;
  float glance_timer_ = 1.8f;
  float idle_gaze_x_ = 0.0f;
  float idle_gaze_y_ = 0.0f;
  uint32_t rng_step_ = 1u;

  void updateBlinkAndGlance(const FaceState& state, float dt_sec, float& blink_factor);
  void drawEye(M5Canvas& canvas, float cx, float cy, float w, float h, float open,
               float slant, float raise, const detail::Rgb& accent,
               Expression expr, float t_sec, bool is_right, bool compact);
  void drawMouth(M5Canvas& canvas, float cx, float cy, float scale,
                 const detail::Rgb& accent, Expression expr, float smooth_audio,
                 float t_sec, bool compact);
};

}  // namespace marvin::faces
