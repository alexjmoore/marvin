#include "face_marvin.hpp"

namespace marvin::faces {

using namespace detail;

namespace {

Rgb marvinAccentFor(Expression expr) {
  switch (expr) {
    case Expression::ReviewNeeded:
      return {255.0f, 182.0f, 36.0f};  // Radiant gold-amber
    case Expression::Error:
      return {255.0f, 54.0f, 72.0f};  // Dramatic crimson alarm
    case Expression::Happy:
      return {56.0f, 255.0f, 206.0f};  // Vibrant emerald-mint
    case Expression::Sleepy:
      return {68.0f, 146.0f, 198.0f};  // Twilight cool teal-blue
    case Expression::Working:
      return {32.0f, 244.0f, 224.0f};  // Electric cyan-emerald
    case Expression::Thinking:
      return {64.0f, 218.0f, 255.0f};  // Holographic ice-cyan
    case Expression::Idle:
    case Expression::Listening:
    case Expression::Speaking:
    default:
      return {24.0f, 252.0f, 184.0f};  // Luminous Marvin emerald-cyan
  }
}

Rgb marvinSecondaryFor(Expression expr) {
  switch (expr) {
    case Expression::ReviewNeeded:
      return {255.0f, 114.0f, 24.0f};  // Warm amber-orange
    case Expression::Error:
      return {255.0f, 136.0f, 34.0f};  // Alarm orange
    case Expression::Happy:
      return {255.0f, 224.0f, 72.0f};  // Begrudging gold sparkle
    case Expression::Listening:
      return {255.0f, 72.0f, 190.0f};  // Neon magenta audio accent
    case Expression::Speaking:
      return {0.0f, 220.0f, 255.0f};  // Electric sky-cyan
    case Expression::Thinking:
      return {148.0f, 92.0f, 255.0f};  // Holographic violet
    case Expression::Working:
      return {120.0f, 255.0f, 140.0f};  // Bright diagnostic lime
    case Expression::Sleepy:
      return {92.0f, 88.0f, 178.0f};  // Soft indigo
    case Expression::Idle:
    default:
      return {0.0f, 198.0f, 255.0f};  // Cyan-blue holographic tint
  }
}

}  // namespace

void MarvinFace::reset() {
  lid_l_ = 0.32f;
  lid_r_ = 0.32f;
  gaze_x_ = 0.0f;
  gaze_y_ = 0.0f;
  glow_intensity_ = 1.0f;
  color_r_ = 24.0f;
  color_g_ = 252.0f;
  color_b_ = 184.0f;
  blink_timer_ = 3.4f;
  blink_phase_ = 0.0f;
  rng_step_ = 17u;
}

void MarvinFace::drawVisorSilhouette(M5Canvas& canvas, float cx, float cy,
                                     float w, float h, bool compact) {
  const uint16_t kSlateBody = rgb565(24, 34, 48);
  const uint16_t kSlateInner = rgb565(36, 50, 68);
  const uint16_t kSlateRim = rgb565(82, 108, 136);
  const uint16_t kChromeSpec = rgb565(172, 206, 236);
  const uint16_t kVisorRecess = rgb565(7, 12, 20);
  const uint16_t kVisorEdge = rgb565(56, 82, 108);

  if (compact) {
    const float vw = std::min(w - 6.0f, h * 3.2f);
    const float vh = h * 0.84f;
    const int32_t vx = static_cast<int32_t>(std::round(cx - vw * 0.5f));
    const int32_t vy = static_cast<int32_t>(std::round(cy - vh * 0.5f));
    const int32_t ivw = static_cast<int32_t>(std::round(vw));
    const int32_t ivh = static_cast<int32_t>(std::round(vh));
    const int32_t vr = std::max<int32_t>(4, ivh / 4);
    canvas.fillRoundRect(vx, vy, ivw, ivh, vr, kSlateBody);
    canvas.drawRoundRect(vx, vy, ivw, ivh, vr, kSlateRim);
    canvas.fillRoundRect(vx + 3, vy + 3, ivw - 6, ivh - 6, std::max<int32_t>(2, vr - 2),
                         kVisorRecess);
    return;
  }

  const bool portrait = (h > w * 1.15f);
  const float scale = portrait ? std::min(w / 280.0f, h / 212.0f)
                               : std::min(w / 320.0f, h / 212.0f);
  const float hw = 248.0f * scale;
  const float hh = (portrait ? 204.0f : 176.0f) * scale;
  const int32_t hx = static_cast<int32_t>(std::round(cx - hw * 0.5f));
  const int32_t hy = static_cast<int32_t>(std::round(cy - hh * 0.5f));
  const int32_t ihw = static_cast<int32_t>(std::round(hw));
  const int32_t ihh = static_cast<int32_t>(std::round(hh));
  const int32_t hr = static_cast<int32_t>(std::round(42.0f * scale));

  // Sculpted brushed slate-indigo helmet chassis with chrome bevel.
  canvas.fillRoundRect(hx, hy, ihw, ihh, hr, kSlateBody);
  canvas.drawRoundRect(hx, hy, ihw, ihh, hr, kSlateRim);
  canvas.drawRoundRect(hx + 1, hy + 1, ihw - 2, ihh - 2, hr - 1, kSlateInner);

  // Crisp top & bottom chrome specular highlights.
  const int32_t spec_w = static_cast<int32_t>(std::round(hw * 0.56f));
  canvas.drawLine(static_cast<int32_t>(std::round(cx - spec_w * 0.5f)), hy + 2,
                  static_cast<int32_t>(std::round(cx + spec_w * 0.5f)), hy + 2,
                  kChromeSpec);
  canvas.drawLine(static_cast<int32_t>(std::round(cx - spec_w * 0.42f)), hy + 3,
                  static_cast<int32_t>(std::round(cx + spec_w * 0.42f)), hy + 3,
                  rgb565(92, 120, 148));
  canvas.drawLine(static_cast<int32_t>(std::round(cx - spec_w * 0.35f)), hy + ihh - 3,
                  static_cast<int32_t>(std::round(cx + spec_w * 0.35f)), hy + ihh - 3,
                  rgb565(64, 86, 110));

  // Recessed dark obsidian-indigo glass visor channel.
  const float vw = 206.0f * scale;
  const float vh = 78.0f * scale;
  const int32_t vx = static_cast<int32_t>(std::round(cx - vw * 0.5f));
  const int32_t vy = static_cast<int32_t>(std::round(cy - 14.0f * scale - vh * 0.5f));
  const int32_t ivw = static_cast<int32_t>(std::round(vw));
  const int32_t ivh = static_cast<int32_t>(std::round(vh));
  const int32_t vr = static_cast<int32_t>(std::round(18.0f * scale));

  canvas.fillRoundRect(vx, vy, ivw, ivh, vr, kVisorRecess);

  // Subtle holographic horizontal scanlines inside glass visor.
  const uint16_t kScan = rgb565(12, 22, 34);
  for (int32_t sy = vy + 6; sy < vy + ivh - 5; sy += 5) {
    canvas.drawLine(vx + vr / 2, sy, vx + ivw - vr / 2, sy, kScan);
  }

  // Subtle diagonal curved glass sheen highlights on upper-left & lower-right corners.
  const uint16_t kSheen = rgb565(28, 46, 66);
  const int32_t sh_len = std::max<int32_t>(8, static_cast<int32_t>(std::round(22.0f * scale)));
  canvas.drawLine(vx + vr / 2 + 4, vy + 5, vx + vr / 2 + 4 - sh_len / 3, vy + 5 + sh_len, kSheen);
  canvas.drawLine(vx + vr / 2 + 10, vy + 5, vx + vr / 2 + 10 - sh_len / 3, vy + 5 + sh_len, kSheen);
  canvas.drawLine(vx + ivw - vr / 2 - 8, vy + ivh - 5 - sh_len / 2,
                  vx + ivw - vr / 2 - 12, vy + ivh - 5, kSheen);

  canvas.drawRoundRect(vx, vy, ivw, ivh, vr, kVisorEdge);

  // Sleek central nose-bridge contour.
  canvas.fillTriangle(
      static_cast<int32_t>(std::round(cx - 10.0f * scale)), vy + ivh + 1,
      static_cast<int32_t>(std::round(cx + 10.0f * scale)), vy + ivh + 1,
      static_cast<int32_t>(std::round(cx)),
      vy + ivh - static_cast<int32_t>(std::round(12.0f * scale)), kSlateBody);
}

void MarvinFace::drawTriangularEye(M5Canvas& canvas, float cx, float cy,
                                   float ew, float eh, float lid_close,
                                   bool is_right, bool happy_curve,
                                   bool error_mode, const Rgb& accent,
                                   float glow_scale) {
  const uint16_t kVisorRecess = rgb565(7, 12, 20);
  const float dir = is_right ? 1.0f : -1.0f;

  const float top_y = cy - eh * 0.44f;
  const float bot_y = cy + eh * 0.52f;
  const float inner_x = cx - dir * ew * 0.46f;
  const float outer_x = cx + dir * ew * 0.52f;
  const float apex_x = cx - dir * ew * 0.06f;
  const float outer_top_y = top_y + (happy_curve ? -eh * 0.08f : eh * 0.14f);

  // Dual-layer neon bloom triangles behind eye.
  const float pad2 = std::max(3.0f, ew * 0.15f);
  const float pad1 = std::max(2.0f, ew * 0.075f);
  canvas.fillTriangle(
      static_cast<int32_t>(std::round(inner_x - dir * pad2)),
      static_cast<int32_t>(std::round(top_y - pad2)),
      static_cast<int32_t>(std::round(outer_x + dir * pad2)),
      static_cast<int32_t>(std::round(outer_top_y - pad2 * 0.5f)),
      static_cast<int32_t>(std::round(apex_x)),
      static_cast<int32_t>(std::round(bot_y + pad2)),
      scaleRgb565(accent, 0.18f * glow_scale));

  canvas.fillTriangle(
      static_cast<int32_t>(std::round(inner_x - dir * pad1)),
      static_cast<int32_t>(std::round(top_y - pad1)),
      static_cast<int32_t>(std::round(outer_x + dir * pad1)),
      static_cast<int32_t>(std::round(outer_top_y - pad1 * 0.5f)),
      static_cast<int32_t>(std::round(apex_x)),
      static_cast<int32_t>(std::round(bot_y + pad1)),
      scaleRgb565(accent, 0.40f * glow_scale));

  // Main vivid emerald-cyan triangle.
  canvas.fillTriangle(
      static_cast<int32_t>(std::round(inner_x)),
      static_cast<int32_t>(std::round(top_y)),
      static_cast<int32_t>(std::round(outer_x)),
      static_cast<int32_t>(std::round(outer_top_y)),
      static_cast<int32_t>(std::round(apex_x)),
      static_cast<int32_t>(std::round(bot_y)), scaleRgb565(accent, glow_scale));

  // Bright luminous inner triangle + white-hot core.
  const float icx = (inner_x + outer_x + apex_x) / 3.0f;
  const float icy = (top_y + outer_top_y + bot_y) / 3.0f;
  canvas.fillTriangle(
      static_cast<int32_t>(std::round(lerpf(icx, inner_x, 0.62f))),
      static_cast<int32_t>(std::round(lerpf(icy, top_y, 0.62f))),
      static_cast<int32_t>(std::round(lerpf(icx, outer_x, 0.62f))),
      static_cast<int32_t>(std::round(lerpf(icy, outer_top_y, 0.62f))),
      static_cast<int32_t>(std::round(lerpf(icx, apex_x, 0.55f))),
      static_cast<int32_t>(std::round(lerpf(icy, bot_y, 0.55f))),
      blendRgb565(accent, {240.0f, 255.0f, 252.0f}, 0.52f * glow_scale));

  canvas.fillTriangle(
      static_cast<int32_t>(std::round(lerpf(icx, inner_x, 0.30f))),
      static_cast<int32_t>(std::round(lerpf(icy, top_y, 0.30f))),
      static_cast<int32_t>(std::round(lerpf(icx, outer_x, 0.30f))),
      static_cast<int32_t>(std::round(lerpf(icy, outer_top_y, 0.30f))),
      static_cast<int32_t>(std::round(lerpf(icx, apex_x, 0.25f))),
      static_cast<int32_t>(std::round(lerpf(icy, bot_y, 0.25f))),
      blendRgb565(accent, {255.0f, 255.0f, 255.0f}, 0.85f * glow_scale));

  if (error_mode) {
    drawThickLine(canvas, cx - ew * 0.45f, cy + eh * 0.25f,
                  cx + ew * 0.45f, cy - eh * 0.22f,
                  std::max(2.0f, eh * 0.14f), kVisorRecess);
  }

  // Animated metallic brow shutter mask (cleanly clipped to eye width!).
  const float c_lid = clampf(lid_close, 0.0f, 0.96f);
  if (c_lid > 0.03f) {
    const float lid_bottom = lerpf(top_y - 2.0f, bot_y - 1.5f, c_lid);
    const int32_t lx = static_cast<int32_t>(std::round(std::min(inner_x, outer_x) - pad2 - 2.0f));
    const int32_t rx = static_cast<int32_t>(std::round(std::max(inner_x, outer_x) + pad2 + 2.0f));
    const int32_t ty = static_cast<int32_t>(std::round(top_y - pad2 - 3.0f));
    const int32_t by = static_cast<int32_t>(std::round(lid_bottom));
    if (by > ty) {
      canvas.fillRect(lx, ty, rx - lx, by - ty, kVisorRecess);
      // Crisp glowing neon edge clipped to actual eye span at lid height.
      const float frac = clampf((lid_bottom - top_y) / std::max(1.0f, bot_y - top_y), 0.0f, 1.0f);
      const float edge_in = lerpf(inner_x, apex_x, frac);
      const float edge_out = lerpf(outer_x, apex_x, frac);
      const int32_t el = static_cast<int32_t>(std::round(std::min(edge_in, edge_out)));
      const int32_t er = static_cast<int32_t>(std::round(std::max(edge_in, edge_out)));
      if (er > el + 2) {
        canvas.drawLine(el, by, er, by, blendRgb565(accent, {255.0f, 255.0f, 255.0f}, 0.35f));
      }
    }
  }
}

void MarvinFace::drawChinSlit(M5Canvas& canvas, float cx, float cy, float w,
                              float h, Expression expr, float smooth_audio,
                              float t_sec, const Rgb& accent, bool compact) {
  const Rgb sec = marvinSecondaryFor(expr);
  const uint16_t kSlitBg = rgb565(6, 10, 18);
  const uint16_t kSlitBorder = rgb565(62, 84, 108);
  const int32_t sx = static_cast<int32_t>(std::round(cx - w * 0.5f));
  const int32_t sy = static_cast<int32_t>(std::round(cy - h * 0.5f));
  const int32_t iw = static_cast<int32_t>(std::round(w));
  const int32_t ih = static_cast<int32_t>(std::round(h));
  const int32_t r = std::max<int32_t>(2, ih / 2);

  canvas.fillRoundRect(sx, sy, iw, ih, r, kSlitBg);
  canvas.drawRoundRect(sx, sy, iw, ih, r, kSlitBorder);

  const uint16_t main_c = to565(accent);
  const uint16_t dim_c = scaleRgb565(accent, 0.32f);

  if (expr == Expression::Speaking || expr == Expression::Listening) {
    // Vibrant multi-color segmented neon equalizer inside the chin slit!
    const int bars = compact ? 7 : 13;
    const float usable_w = w - (compact ? 6.0f : 14.0f);
    const float step = usable_w / static_cast<float>(bars);
    const float bw = std::max(2.0f, step * 0.62f);
    const float half = static_cast<float>(bars - 1) * 0.5f;

    for (int i = 0; i < bars; ++i) {
      const float dist = std::fabs(static_cast<float>(i) - half) / std::max(1.0f, half);
      const float env = 1.0f - dist * 0.55f;
      const float wave = 0.5f + 0.5f * std::sin(t_sec * (expr == Expression::Speaking ? 16.0f : 9.0f) +
                                                static_cast<float>(i) * 0.85f);
      const float energy = smooth_audio * (0.6f + 0.4f * wave) + 0.14f * wave;
      const float bh = clampf(2.0f + energy * env * (h - 3.5f), 2.0f, h - 3.0f);
      const float bx = cx + (static_cast<float>(i) - half) * step;
      const Rgb bar_rgb = (dist < 0.35f)
                              ? lerpRgb(accent, {255.0f, 232.0f, 96.0f}, 0.55f * energy)
                              : lerpRgb(accent, sec, dist * 0.85f);
      canvas.fillRoundRect(static_cast<int32_t>(std::round(bx - bw * 0.5f)),
                           static_cast<int32_t>(std::round(cy - bh * 0.5f)),
                           static_cast<int32_t>(std::round(bw)),
                           static_cast<int32_t>(std::round(bh)), 1, to565(bar_rgb));
    }
  } else if (expr == Expression::Working || expr == Expression::Thinking) {
    // Dual-tone holographic scanner blip gliding back & forth.
    const float speed = (expr == Expression::Working) ? 3.4f : 1.5f;
    const float u = 0.5f + 0.5f * std::sin(t_sec * speed);
    const float seg_w = w * 0.26f;
    const float gx = sx + 4.0f + u * (w - seg_w - 8.0f);
    canvas.fillRoundRect(static_cast<int32_t>(std::round(gx - 2.0f)), sy + 2,
                         static_cast<int32_t>(std::round(seg_w + 4.0f)),
                         std::max<int32_t>(2, ih - 4), 1, scaleRgb565(sec, 0.55f));
    canvas.fillRoundRect(static_cast<int32_t>(std::round(gx)), sy + 2,
                         static_cast<int32_t>(std::round(seg_w)),
                         std::max<int32_t>(2, ih - 4), 1, main_c);
  } else if (expr == Expression::ReviewNeeded) {
    const float pulse = 0.45f + 0.55f * std::sin(t_sec * 5.0f);
    const float pw = w * (0.38f + 0.30f * pulse);
    canvas.fillRoundRect(static_cast<int32_t>(std::round(cx - pw * 0.5f)), sy + 2,
                         static_cast<int32_t>(std::round(pw)),
                         std::max<int32_t>(2, ih - 4), 1,
                         blendRgb565(sec, accent, pulse));
  } else if (expr == Expression::Error) {
    const bool flash = std::sin(t_sec * 12.0f) > 0.0f;
    canvas.fillRoundRect(sx + 4, sy + 2, iw - 8, std::max<int32_t>(2, ih - 4), 1,
                         flash ? main_c : dim_c);
  } else if (expr == Expression::Happy) {
    const float pw = w * 0.48f;
    canvas.fillRoundRect(static_cast<int32_t>(std::round(cx - pw * 0.5f)), sy + 2,
                         static_cast<int32_t>(std::round(pw)),
                         std::max<int32_t>(2, ih - 4), 1,
                         blendRgb565(accent, sec, 0.25f));
  } else {
    const float breath = 0.5f + 0.5f * std::sin(t_sec * 1.3f);
    const float pw = w * (0.30f + 0.16f * breath);
    canvas.fillRoundRect(static_cast<int32_t>(std::round(cx - pw * 0.5f)),
                         static_cast<int32_t>(std::round(cy - 1.5f)),
                         static_cast<int32_t>(std::round(pw)), 3, 1,
                         scaleRgb565(accent, 0.42f + 0.30f * breath));
  }
}

void MarvinFace::render(M5Canvas& canvas, const FaceState& state, float dt_sec,
                        float smooth_audio) {
  const int32_t w = canvas.width();
  const int32_t h = canvas.height();
  if (w <= 0 || h <= 0) return;

  const bool compact = state.compact_mode || (h < 110);
  const float t_sec = static_cast<float>(state.now_ms) * 0.001f;

  // Slow heavy Marvin blink (0.36s total, reluctant open).
  float blink_add = 0.0f;
  const bool allow_blink = (state.expression != Expression::Sleepy &&
                            state.expression != Expression::Error);
  if (allow_blink) {
    constexpr float kHeavyBlink = 0.36f;
    if (blink_phase_ > 0.0f) {
      blink_phase_ += dt_sec;
      const float u = clampf(blink_phase_ / kHeavyBlink, 0.0f, 1.0f);
      if (u < 0.28f) {
        blink_add = smoothstep(u / 0.28f);
      } else if (u < 0.55f) {
        blink_add = 1.0f;
      } else {
        blink_add = 1.0f - smoothstep((u - 0.55f) / 0.45f);
      }
      if (blink_phase_ >= kHeavyBlink) {
        blink_phase_ = 0.0f;
        ++rng_step_;
        blink_timer_ = 3.2f + hash01(rng_step_ * 4999u + (state.now_ms >> 7)) * 3.8f;
      }
    } else {
      blink_timer_ -= dt_sec;
      if (blink_timer_ <= 0.0f) {
        blink_phase_ = 0.001f;
      }
    }
  } else {
    blink_phase_ = 0.0f;
  }

  float t_lid_l = 0.34f;
  float t_lid_r = 0.34f;
  float t_gx = 0.0f;
  float t_gy = 0.0f;
  float t_glow = 0.96f;

  switch (state.expression) {
    case Expression::Idle: {
      const float sigh = 0.5f + 0.5f * std::sin(t_sec * 1.15f);
      t_lid_l = 0.30f + sigh * 0.14f;
      t_lid_r = 0.30f + sigh * 0.14f;
      t_gy = sigh * 0.22f;
      break;
    }
    case Expression::Sleepy:
      t_lid_l = 0.72f + 0.06f * std::sin(t_sec * 1.1f);
      t_lid_r = 0.72f + 0.06f * std::sin(t_sec * 1.1f);
      t_glow = 0.68f;
      break;
    case Expression::Listening:
      t_lid_l = 0.08f;
      t_lid_r = 0.08f;
      t_glow = 1.0f;
      break;
    case Expression::Thinking:
      t_lid_l = 0.44f;
      t_lid_r = 0.20f;
      t_gx = std::sin(t_sec * 1.3f) * 0.75f;
      break;
    case Expression::Working:
      t_lid_l = 0.52f;
      t_lid_r = 0.52f;
      t_gx = std::sin(t_sec * 3.1f) * 0.85f;
      t_glow = 1.0f;
      break;
    case Expression::Speaking:
      t_lid_l = 0.20f - smooth_audio * 0.10f;
      t_lid_r = 0.20f - smooth_audio * 0.10f;
      t_glow = 1.0f;
      break;
    case Expression::ReviewNeeded:
      t_lid_l = 0.46f;
      t_lid_r = 0.05f;
      t_gx = 0.45f;
      t_glow = 1.0f;
      break;
    case Expression::Happy:
      t_lid_l = 0.16f;
      t_lid_r = 0.16f;
      t_gy = -0.15f;
      break;
    case Expression::Error:
      t_lid_l = 0.24f;
      t_lid_r = 0.24f;
      t_glow = 0.78f + 0.22f * std::sin(t_sec * 14.0f);
      break;
  }

  lid_l_ = expLerp(lid_l_, t_lid_l, 8.0f, dt_sec);
  lid_r_ = expLerp(lid_r_, t_lid_r, 8.0f, dt_sec);
  gaze_x_ = expLerp(gaze_x_, t_gx, 7.0f, dt_sec);
  gaze_y_ = expLerp(gaze_y_, t_gy, 7.0f, dt_sec);
  glow_intensity_ = expLerp(glow_intensity_, t_glow, 8.0f, dt_sec);

  const Rgb target_c = marvinAccentFor(state.expression);
  color_r_ = expLerp(color_r_, target_c.r, 8.0f, dt_sec);
  color_g_ = expLerp(color_g_, target_c.g, 8.0f, dt_sec);
  color_b_ = expLerp(color_b_, target_c.b, 8.0f, dt_sec);
  const Rgb accent{color_r_, color_g_, color_b_};
  const Rgb sec = marvinSecondaryFor(state.expression);

  // Deep obsidian-space background with subtle mood rim aura!
  canvas.fillScreen(rgb565(5, 8, 14));

  const float cx = static_cast<float>(w) * 0.5f;
  const float cy = static_cast<float>(h) * 0.5f;
  const float sigh_y =
      (state.expression == Expression::Idle ? std::sin(t_sec * 1.15f) * (compact ? 0.8f : 2.5f) : 0.0f);

  if (!compact) {
    const float aura_r = std::min(static_cast<float>(w), static_cast<float>(h)) * 0.47f;
    drawRadialAura(canvas, cx, cy, aura_r, lerpRgb(accent, sec, 0.45f), 0.95f);
  }

  drawVisorSilhouette(canvas, cx, cy + sigh_y * 0.4f, static_cast<float>(w),
                      static_cast<float>(h), compact);

  const bool portrait = !compact && (h > w * 1.15f);
  const float scale = compact
                          ? std::min(static_cast<float>(w) / 80.0f, static_cast<float>(h) / 64.0f)
                          : (portrait ? std::min(static_cast<float>(w) / 280.0f, static_cast<float>(h) / 212.0f)
                                      : std::min(static_cast<float>(w) / 320.0f, static_cast<float>(h) / 212.0f));

  // Glowing mood-colored ear-pod LEDs on both sides of helmet (full mode)!
  if (!compact) {
    const float hw = 248.0f * scale;
    const int32_t hx = static_cast<int32_t>(std::round(cx - hw * 0.5f));
    const int32_t ihw = static_cast<int32_t>(std::round(hw));
    const int32_t pod_y = static_cast<int32_t>(std::round(cy - 6.0f * scale + sigh_y * 0.4f));
    const int32_t pod_w = std::max<int32_t>(4, static_cast<int32_t>(std::round(7.0f * scale)));
    const int32_t pod_h = std::max<int32_t>(16, static_cast<int32_t>(std::round(40.0f * scale)));
    const float led_pulse =
        (state.expression == Expression::Error)
            ? (0.4f + 0.6f * (0.5f + 0.5f * std::sin(t_sec * 14.0f)))
            : (0.72f + 0.28f * std::sin(t_sec * 3.0f) + smooth_audio * 0.25f);
    const uint16_t pod_body = rgb565(56, 74, 96);
    const uint16_t pod_led = scaleRgb565(lerpRgb(accent, sec, 0.35f), clampf(led_pulse, 0.3f, 1.0f));
    const int32_t lx = std::max<int32_t>(1, hx - pod_w + 2);
    const int32_t rx = std::min<int32_t>(w - pod_w - 1, hx + ihw - 2);
    // Left & right ear pods with neon LED strip.
    canvas.fillRoundRect(lx, pod_y - pod_h / 2, pod_w, pod_h, 2, pod_body);
    canvas.fillRoundRect(lx + 1, pod_y - pod_h / 3, std::max<int32_t>(2, pod_w - 2), pod_h * 2 / 3, 1, pod_led);
    canvas.fillRoundRect(rx, pod_y - pod_h / 2, pod_w, pod_h, 2, pod_body);
    canvas.fillRoundRect(rx + 1, pod_y - pod_h / 3, std::max<int32_t>(2, pod_w - 2), pod_h * 2 / 3, 1, pod_led);
  }

  const bool compact_with_slit = compact && (w >= h * 2);
  const float eye_cy = compact
                           ? (cy - (compact_with_slit ? 5.5f : 3.0f) * scale + sigh_y)
                           : (cy - 14.0f * scale + sigh_y);
  const float eye_sep = compact ? 18.0f * scale : 49.0f * scale;
  const float eye_w = compact ? 22.0f * scale : 60.0f * scale;
  const float eye_h = compact ? 15.0f * scale : 42.0f * scale;

  const float gx_px = gaze_x_ * (compact ? 2.5f : 9.0f) * scale;
  const float gy_px = gaze_y_ * (compact ? 1.5f : 5.0f) * scale;

  // Dual-tone holographic diagnostic scanner beam behind eyes during Working/Thinking.
  if (state.expression == Expression::Working || state.expression == Expression::Thinking) {
    const float span = compact ? (eye_sep * 1.7f) : (90.0f * scale);
    const float spd = (state.expression == Expression::Working) ? 3.8f : 1.7f;
    const float scan_x = cx + std::sin(t_sec * spd) * span;
    const float trail = (std::cos(t_sec * spd) >= 0.0f ? -1.0f : 1.0f) * (compact ? 3.0f : 8.0f) * scale;
    const float scan_h = eye_h * 1.20f;
    const int32_t sy0 = static_cast<int32_t>(std::round(eye_cy - scan_h * 0.5f));
    const int32_t sy1 = static_cast<int32_t>(std::round(eye_cy + scan_h * 0.5f));
    canvas.drawLine(static_cast<int32_t>(std::round(scan_x + trail)), sy0 + 3,
                    static_cast<int32_t>(std::round(scan_x + trail)), sy1 - 3,
                    scaleRgb565(sec, 0.35f));
    canvas.drawLine(static_cast<int32_t>(std::round(scan_x + trail * 0.45f)), sy0 + 1,
                    static_cast<int32_t>(std::round(scan_x + trail * 0.45f)), sy1 - 1,
                    scaleRgb565(sec, 0.65f));
    canvas.drawLine(static_cast<int32_t>(std::round(scan_x)), sy0,
                    static_cast<int32_t>(std::round(scan_x)), sy1,
                    blendRgb565(accent, {255.0f, 255.0f, 255.0f}, 0.65f));
  }

  const float eff_lid_l = clampf(std::max(lid_l_, blink_add), 0.0f, 0.96f);
  const float eff_lid_r = clampf(std::max(lid_r_, blink_add), 0.0f, 0.96f);
  const bool happy_curve = (state.expression == Expression::Happy);
  const bool error_mode = (state.expression == Expression::Error);

  drawTriangularEye(canvas, cx - eye_sep + gx_px, eye_cy + gy_px, eye_w, eye_h,
                    eff_lid_l, false, happy_curve, error_mode, accent,
                    glow_intensity_);
  drawTriangularEye(canvas, cx + eye_sep + gx_px, eye_cy + gy_px, eye_w, eye_h,
                    eff_lid_r, true, happy_curve, error_mode, accent,
                    glow_intensity_);

  // Chin speaker slit (full mode or wide compact mode).
  if (!compact) {
    drawChinSlit(canvas, cx, cy + (portrait ? 60.0f : 54.0f) * scale + sigh_y * 0.3f,
                 124.0f * scale, 16.0f * scale, state.expression, smooth_audio,
                 t_sec, accent, false);
  } else if (compact_with_slit) {
    drawChinSlit(canvas, cx, cy + 12.5f * scale, 60.0f * scale, 6.5f * scale,
                 state.expression, smooth_audio, t_sec, accent, true);
  }

  // Radiant amber exclamation glint on ReviewNeeded, or begrudging emerald-gold sparkle on Happy!
  if (state.expression == Expression::ReviewNeeded) {
    const float pulse = 0.55f + 0.45f * std::sin(t_sec * 5.2f);
    const Rgb amber{255.0f, 192.0f, 38.0f};
    const float br = (compact ? 6.5f : 14.0f) * scale;
    const float bx = compact
                         ? std::min(static_cast<float>(w) - br - 6.0f,
                                    cx + eye_sep + eye_w * 0.95f)
                         : std::min(static_cast<float>(w) - br - 4.0f,
                                    cx + 102.0f * scale);
    const float by = compact
                         ? (cy - (compact_with_slit ? 4.0f : 2.0f) * scale)
                         : (cy - (portrait ? 74.0f : 62.0f) * scale);
    if (bx + br < static_cast<float>(w) - 1.0f && by - br > 1.0f) {
      canvas.fillCircle(static_cast<int32_t>(std::round(bx)),
                        static_cast<int32_t>(std::round(by)),
                        static_cast<int32_t>(std::round(br * (1.15f + 0.2f * pulse))),
                        scaleRgb565(sec, 0.30f * pulse));
      canvas.drawCircle(static_cast<int32_t>(std::round(bx)),
                        static_cast<int32_t>(std::round(by)),
                        static_cast<int32_t>(std::round(br)), to565(amber));
      drawExclamationGlyph(canvas, bx, by, br * 1.25f, rgb565(255, 236, 140));
    }
  } else if (state.expression == Expression::Happy && !compact) {
    const float sr = (5.0f + 2.5f * (0.5f + 0.5f * std::sin(t_sec * 5.0f))) * scale;
    const float sx = std::min(static_cast<float>(w) - sr - 5.0f, cx + 100.0f * scale);
    const float sy = std::max(sr + 5.0f, cy - (portrait ? 72.0f : 60.0f) * scale);
    drawSparkle4(canvas, sx, sy, sr, to565(sec), rgb565(255, 255, 255));
  }
}

}  // namespace marvin::faces
