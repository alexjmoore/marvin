#pragma once

#include <M5Unified.h>
#include <algorithm>
#include <cmath>
#include <cstdint>

namespace marvin::faces {

enum class Expression : uint8_t {
  Idle,
  Sleepy,
  Listening,
  Thinking,
  Working,
  Speaking,
  ReviewNeeded,
  Happy,
  Error
};

enum class FaceTheme : uint8_t {
  CyberBot,
  Marvin,
  PixelBuddy,
  OrbWave
};

struct FaceState {
  Expression expression = Expression::Idle;
  float audio_level = 0.0f;  // 0.0..1.0
  float battery_pct = 100.0f;
  bool ble_connected = false;
  bool muted = false;
  uint32_t now_ms = 0;
  bool compact_mode = false;
};

namespace detail {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kTwoPi = 6.28318530717958647692f;

inline constexpr float clampf(float v, float lo, float hi) {
  return (v < lo) ? lo : ((v > hi) ? hi : v);
}

inline constexpr float lerpf(float a, float b, float t) {
  return a + (b - a) * t;
}

inline float smoothstep(float t) {
  t = clampf(t, 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

inline float expLerp(float current, float target, float speed, float dt_sec) {
  if (dt_sec <= 0.0f) return current;
  const float alpha = 1.0f - std::exp(-speed * dt_sec);
  return current + (target - current) * clampf(alpha, 0.0f, 1.0f);
}

inline constexpr uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b) {
  return static_cast<uint16_t>(((static_cast<uint16_t>(r) & 0xF8u) << 8) |
                               ((static_cast<uint16_t>(g) & 0xFCu) << 3) |
                               (static_cast<uint16_t>(b) >> 3));
}

struct Rgb {
  float r;
  float g;
  float b;
};

inline constexpr Rgb lerpRgb(const Rgb& a, const Rgb& b, float t) {
  return {lerpf(a.r, b.r, t), lerpf(a.g, b.g, t), lerpf(a.b, b.b, t)};
}

inline uint16_t to565(const Rgb& c) {
  const uint8_t r = static_cast<uint8_t>(clampf(c.r, 0.0f, 255.0f));
  const uint8_t g = static_cast<uint8_t>(clampf(c.g, 0.0f, 255.0f));
  const uint8_t b = static_cast<uint8_t>(clampf(c.b, 0.0f, 255.0f));
  return rgb565(r, g, b);
}

inline uint16_t scaleRgb565(const Rgb& c, float scale) {
  return to565({c.r * scale, c.g * scale, c.b * scale});
}

inline uint16_t blendRgb565(const Rgb& a, const Rgb& b, float t) {
  return to565(lerpRgb(a, b, clampf(t, 0.0f, 1.0f)));
}

inline uint32_t hash32(uint32_t x) {
  x ^= x >> 16;
  x *= 0x7feb352du;
  x ^= x >> 15;
  x *= 0x846ca68bu;
  x ^= x >> 16;
  return x;
}

inline float hash01(uint32_t seed) {
  return static_cast<float>(hash32(seed) & 0x00FFFFFFu) / 16777215.0f;
}

// Draws a rounded thick line segment using core M5Canvas primitives only.
inline void drawThickLine(M5Canvas& canvas, float x0, float y0, float x1, float y1,
                          float thickness, uint16_t color) {
  const float r = thickness * 0.5f;
  const int32_t ir = static_cast<int32_t>(std::round(r));
  if (ir <= 0) {
    canvas.drawLine(static_cast<int32_t>(std::round(x0)),
                    static_cast<int32_t>(std::round(y0)),
                    static_cast<int32_t>(std::round(x1)),
                    static_cast<int32_t>(std::round(y1)), color);
    return;
  }

  const float dx = x1 - x0;
  const float dy = y1 - y0;
  const float len = std::sqrt(dx * dx + dy * dy);
  if (len < 0.5f) {
    canvas.fillCircle(static_cast<int32_t>(std::round(x0)),
                      static_cast<int32_t>(std::round(y0)), ir, color);
    return;
  }

  const float nx = (-dy / len) * r;
  const float ny = (dx / len) * r;

  const int32_t ax = static_cast<int32_t>(std::round(x0 + nx));
  const int32_t ay = static_cast<int32_t>(std::round(y0 + ny));
  const int32_t bx = static_cast<int32_t>(std::round(x0 - nx));
  const int32_t by = static_cast<int32_t>(std::round(y0 - ny));
  const int32_t cx = static_cast<int32_t>(std::round(x1 + nx));
  const int32_t cy = static_cast<int32_t>(std::round(y1 + ny));
  const int32_t ex = static_cast<int32_t>(std::round(x1 - nx));
  const int32_t ey = static_cast<int32_t>(std::round(y1 - ny));

  canvas.fillTriangle(ax, ay, bx, by, cx, cy, color);
  canvas.fillTriangle(bx, by, ex, ey, cx, cy, color);
  canvas.fillCircle(static_cast<int32_t>(std::round(x0)),
                    static_cast<int32_t>(std::round(y0)), ir, color);
  canvas.fillCircle(static_cast<int32_t>(std::round(x1)),
                    static_cast<int32_t>(std::round(y1)), ir, color);
}

// Draws a crisp geometric 'Z' glyph without relying on bitmap fonts.
inline void drawGlyphZ(M5Canvas& canvas, float cx, float cy, float size,
                       float thickness, uint16_t color) {
  const float hs = size * 0.5f;
  const float x0 = cx - hs;
  const float x1 = cx + hs;
  const float y0 = cy - hs;
  const float y1 = cy + hs;
  drawThickLine(canvas, x0, y0, x1, y0, thickness, color);
  drawThickLine(canvas, x1, y0, x0, y1, thickness, color);
  drawThickLine(canvas, x0, y1, x1, y1, thickness, color);
}

// Draws a crisp geometric '!' badge centered at (cx, cy).
inline void drawExclamationGlyph(M5Canvas& canvas, float cx, float cy, float height,
                                 uint16_t color) {
  const float w = std::max(2.0f, height * 0.22f);
  const float bar_h = height * 0.56f;
  const float top_y = cy - height * 0.5f;
  canvas.fillRoundRect(static_cast<int32_t>(std::round(cx - w * 0.5f)),
                       static_cast<int32_t>(std::round(top_y)),
                       static_cast<int32_t>(std::round(w)),
                       static_cast<int32_t>(std::round(bar_h)),
                       static_cast<int32_t>(std::round(w * 0.45f)), color);
  const int32_t dot_r = std::max<int32_t>(1, static_cast<int32_t>(std::round(w * 0.55f)));
  const int32_t dot_y = static_cast<int32_t>(std::round(cy + height * 0.36f));
  canvas.fillCircle(static_cast<int32_t>(std::round(cx)), dot_y, dot_r, color);
}

// Draws a soft dark-tinted radial mood aura behind a character without alpha buffers.
inline void drawRadialAura(M5Canvas& canvas, float cx, float cy, float max_r,
                           const Rgb& tint, float intensity = 1.0f) {
  const int32_t icx = static_cast<int32_t>(std::round(cx));
  const int32_t icy = static_cast<int32_t>(std::round(cy));
  const float r0 = max_r;
  const float r1 = max_r * 0.72f;
  const float r2 = max_r * 0.46f;
  if (r0 >= 4.0f) {
    canvas.fillCircle(icx, icy, static_cast<int32_t>(std::round(r0)),
                      scaleRgb565(tint, 0.08f * intensity));
  }
  if (r1 >= 3.0f) {
    canvas.fillCircle(icx, icy, static_cast<int32_t>(std::round(r1)),
                      scaleRgb565(tint, 0.14f * intensity));
  }
  if (r2 >= 2.0f) {
    canvas.fillCircle(icx, icy, static_cast<int32_t>(std::round(r2)),
                      scaleRgb565(tint, 0.21f * intensity));
  }
}

// Draws a crisp 4-point diamond starburst sparkle centered at (cx, cy).
inline void drawSparkle4(M5Canvas& canvas, float cx, float cy, float radius,
                         uint16_t color, uint16_t core_color) {
  if (radius < 1.5f) return;
  const float arm = radius;
  const float waist = std::max(1.0f, radius * 0.26f);
  const int32_t icx = static_cast<int32_t>(std::round(cx));
  const int32_t icy = static_cast<int32_t>(std::round(cy));
  const int32_t ia = static_cast<int32_t>(std::round(arm));
  const int32_t iw = static_cast<int32_t>(std::round(waist));

  canvas.fillTriangle(icx, icy - ia, icx - iw, icy, icx + iw, icy, color);
  canvas.fillTriangle(icx, icy + ia, icx - iw, icy, icx + iw, icy, color);
  canvas.fillTriangle(icx - ia, icy, icx, icy - iw, icx, icy + iw, color);
  canvas.fillTriangle(icx + ia, icy, icx, icy - iw, icx, icy + iw, color);
  canvas.fillCircle(icx, icy, std::max<int32_t>(1, iw), core_color);
}

// Smooth 4-stop vibrant neon spectrum: cyan -> mint -> gold -> magenta -> cyan.
inline Rgb neonSpectrum(float t) {
  float u = t - std::floor(t);
  constexpr Rgb kCyan{0.0f, 240.0f, 255.0f};
  constexpr Rgb kMint{48.0f, 255.0f, 196.0f};
  constexpr Rgb kGold{255.0f, 212.0f, 52.0f};
  constexpr Rgb kMagenta{255.0f, 68.0f, 186.0f};
  if (u < 0.333f) {
    return lerpRgb(kCyan, kMint, u * 3.0f);
  }
  if (u < 0.666f) {
    return lerpRgb(kMint, kGold, (u - 0.333f) * 3.0f);
  }
  return lerpRgb(kGold, kMagenta, (u - 0.666f) * 3.0f);
}

class FaceRenderer {
 public:
  virtual ~FaceRenderer() = default;
  virtual void reset() = 0;
  virtual void render(M5Canvas& canvas, const FaceState& state, float dt_sec,
                      float smooth_audio) = 0;
};

}  // namespace detail

}  // namespace marvin::faces
