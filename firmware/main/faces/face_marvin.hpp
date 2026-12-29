#pragma once

#include "face_types.hpp"

namespace marvin::faces {

class MarvinFace final : public detail::FaceRenderer {
 public:
  void reset() override;
  void render(M5Canvas& canvas, const FaceState& state, float dt_sec,
              float smooth_audio) override;

 private:
  float lid_l_ = 0.30f;       // 0 = fully wide, 1 = fully closed
  float lid_r_ = 0.30f;
  float gaze_x_ = 0.0f;
  float gaze_y_ = 0.0f;
  float glow_intensity_ = 1.0f;
  float color_r_ = 24.0f;
  float color_g_ = 242.0f;
  float color_b_ = 178.0f;

  // Slow heavy Marvin blink state.
  float blink_timer_ = 3.6f;
  float blink_phase_ = 0.0f;
  uint32_t rng_step_ = 17u;

  void drawVisorSilhouette(M5Canvas& canvas, float cx, float cy, float w, float h,
                           bool compact);
  void drawTriangularEye(M5Canvas& canvas, float cx, float cy, float ew, float eh,
                         float lid_close, bool is_right, bool happy_curve,
                         bool error_mode, const detail::Rgb& accent,
                         float glow_scale);
  void drawChinSlit(M5Canvas& canvas, float cx, float cy, float w, float h,
                    Expression expr, float smooth_audio, float t_sec,
                    const detail::Rgb& accent, bool compact);
};

}  // namespace marvin::faces
