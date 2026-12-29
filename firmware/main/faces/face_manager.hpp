#pragma once

#include "face_cyber_bot.hpp"
#include "face_marvin.hpp"
#include "face_orb_wave.hpp"
#include "face_pixel_buddy.hpp"
#include "face_types.hpp"

namespace marvin::faces {

class FaceManager {
 public:
  void init();
  void setTheme(FaceTheme theme);
  FaceTheme theme() const;
  FaceTheme nextTheme();
  FaceTheme prevTheme();

  static const char* themeName(FaceTheme t);
  static bool parseTheme(const char* name, FaceTheme& out);
  static bool parseExpression(const char* name, Expression& out);

  void render(M5Canvas& canvas, const FaceState& state);

 private:
  FaceTheme theme_ = FaceTheme::CyberBot;
  bool initialized_ = false;
  bool has_prev_time_ = false;
  uint32_t last_ms_ = 0;
  float smooth_audio_ = 0.0f;

  CyberBotFace cyber_bot_;
  MarvinFace marvin_;
  PixelBuddyFace pixel_buddy_;
  OrbWaveFace orb_wave_;

  detail::FaceRenderer& activeRenderer();
};

}  // namespace marvin::faces
