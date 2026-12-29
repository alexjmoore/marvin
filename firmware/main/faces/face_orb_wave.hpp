#pragma once

#include "face_types.hpp"

namespace marvin::faces {

class OrbWaveFace final : public detail::FaceRenderer {
 public:
  void reset() override;
  void render(M5Canvas& canvas, const FaceState& state, float dt_sec,
              float smooth_audio) override;

 private:
  float core_scale_ = 1.0f;
  float ring_energy_ = 0.25f;
  float spin_angle_ = 0.0f;
  float color_r_ = 24.0f;
  float color_g_ = 216.0f;
  float color_b_ = 255.0f;
  float core_r_ = 210.0f;
  float core_g_ = 248.0f;
  float core_b_ = 255.0f;
};

}  // namespace marvin::faces
