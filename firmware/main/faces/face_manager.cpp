#include "face_manager.hpp"

#include <cctype>

namespace marvin::faces {

namespace {

bool iequals(const char* a, const char* b) {
  if (!a || !b) return false;
  while (*a && *b) {
    if (std::tolower(static_cast<unsigned char>(*a)) !=
        std::tolower(static_cast<unsigned char>(*b))) {
      return false;
    }
    ++a;
    ++b;
  }
  return *a == '\0' && *b == '\0';
}

}  // namespace

void FaceManager::init() {
  cyber_bot_.reset();
  marvin_.reset();
  pixel_buddy_.reset();
  orb_wave_.reset();
  has_prev_time_ = false;
  last_ms_ = 0;
  smooth_audio_ = 0.0f;
  initialized_ = true;
}

void FaceManager::setTheme(FaceTheme theme) {
  if (theme_ != theme) {
    theme_ = theme;
    activeRenderer().reset();
  }
}

FaceTheme FaceManager::theme() const {
  return theme_;
}

FaceTheme FaceManager::nextTheme() {
  switch (theme_) {
    case FaceTheme::CyberBot:
      setTheme(FaceTheme::Marvin);
      break;
    case FaceTheme::Marvin:
      setTheme(FaceTheme::PixelBuddy);
      break;
    case FaceTheme::PixelBuddy:
      setTheme(FaceTheme::OrbWave);
      break;
    case FaceTheme::OrbWave:
    default:
      setTheme(FaceTheme::CyberBot);
      break;
  }
  return theme_;
}

FaceTheme FaceManager::prevTheme() {
  switch (theme_) {
    case FaceTheme::CyberBot:
      setTheme(FaceTheme::OrbWave);
      break;
    case FaceTheme::Marvin:
      setTheme(FaceTheme::CyberBot);
      break;
    case FaceTheme::PixelBuddy:
      setTheme(FaceTheme::Marvin);
      break;
    case FaceTheme::OrbWave:
    default:
      setTheme(FaceTheme::PixelBuddy);
      break;
  }
  return theme_;
}

const char* FaceManager::themeName(FaceTheme t) {
  switch (t) {
    case FaceTheme::CyberBot:
      return "cyber_bot";
    case FaceTheme::Marvin:
      return "marvin";
    case FaceTheme::PixelBuddy:
      return "pixel_buddy";
    case FaceTheme::OrbWave:
      return "orb_wave";
    default:
      return "cyber_bot";
  }
}

bool FaceManager::parseTheme(const char* name, FaceTheme& out) {
  if (!name || name[0] == '\0') return false;
  if (iequals(name, "cyber_bot") || iequals(name, "cyberbot")) {
    out = FaceTheme::CyberBot;
    return true;
  }
  if (iequals(name, "marvin")) {
    out = FaceTheme::Marvin;
    return true;
  }
  if (iequals(name, "pixel_buddy") || iequals(name, "pixelbuddy")) {
    out = FaceTheme::PixelBuddy;
    return true;
  }
  if (iequals(name, "orb_wave") || iequals(name, "orbwave")) {
    out = FaceTheme::OrbWave;
    return true;
  }
  return false;
}

bool FaceManager::parseExpression(const char* name, Expression& out) {
  if (!name || name[0] == '\0') return false;
  if (iequals(name, "idle")) {
    out = Expression::Idle;
    return true;
  }
  if (iequals(name, "sleepy")) {
    out = Expression::Sleepy;
    return true;
  }
  if (iequals(name, "listening")) {
    out = Expression::Listening;
    return true;
  }
  if (iequals(name, "thinking")) {
    out = Expression::Thinking;
    return true;
  }
  if (iequals(name, "working")) {
    out = Expression::Working;
    return true;
  }
  if (iequals(name, "speaking")) {
    out = Expression::Speaking;
    return true;
  }
  if (iequals(name, "review_needed") || iequals(name, "review")) {
    out = Expression::ReviewNeeded;
    return true;
  }
  if (iequals(name, "happy")) {
    out = Expression::Happy;
    return true;
  }
  if (iequals(name, "error")) {
    out = Expression::Error;
    return true;
  }
  return false;
}

detail::FaceRenderer& FaceManager::activeRenderer() {
  switch (theme_) {
    case FaceTheme::CyberBot:
      return cyber_bot_;
    case FaceTheme::Marvin:
      return marvin_;
    case FaceTheme::PixelBuddy:
      return pixel_buddy_;
    case FaceTheme::OrbWave:
      return orb_wave_;
    default:
      return cyber_bot_;
  }
}

void FaceManager::render(M5Canvas& canvas, const FaceState& state) {
  if (!initialized_) {
    init();
  }

  float dt_sec = 0.033f;
  if (has_prev_time_) {
    const uint32_t delta_ms = state.now_ms - last_ms_;
    dt_sec = detail::clampf(static_cast<float>(delta_ms) * 0.001f, 0.0f, 0.10f);
  }
  last_ms_ = state.now_ms;
  has_prev_time_ = true;

  float target_audio = detail::clampf(state.audio_level, 0.0f, 1.0f);
  if (state.muted && state.expression == Expression::Listening) {
    target_audio = 0.0f;
  }
  const float audio_speed = (target_audio > smooth_audio_) ? 24.0f : 9.0f;
  smooth_audio_ = detail::expLerp(smooth_audio_, target_audio, audio_speed, dt_sec);

  activeRenderer().render(canvas, state, dt_sec, smooth_audio_);
}

}  // namespace marvin::faces
