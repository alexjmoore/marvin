#pragma once

#include "face_types.hpp"

namespace marvin::faces {

class PixelBuddyFace final : public detail::FaceRenderer {
 public:
  void reset() override;
  void render(M5Canvas& canvas, const FaceState& state, float dt_sec,
              float smooth_audio) override;

 private:
  float blink_timer_ = 3.0f;
  float blink_phase_ = 0.0f;
  float glance_timer_ = 2.4f;
  int8_t idle_gaze_x_ = 0;
  int8_t idle_gaze_y_ = 0;
  float color_r_ = 92.0f;
  float color_g_ = 232.0f;
  float color_b_ = 255.0f;
  uint32_t rng_step_ = 41u;
};

}  // namespace marvin::faces
