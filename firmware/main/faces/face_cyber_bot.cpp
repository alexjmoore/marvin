#include "face_cyber_bot.hpp"

namespace marvin::faces {

using namespace detail;

namespace {

Rgb targetAccentFor(Expression expr) {
  switch (expr) {
    case Expression::Happy:
      return {44.0f, 255.0f, 206.0f};  // Vibrant mint-aqua
    case Expression::Working:
      return {46.0f, 246.0f, 192.0f};  // Electric lime-cyan
    case Expression::ReviewNeeded:
      return {255.0f, 186.0f, 34.0f};  // Radiant golden-amber
    case Expression::Sleepy:
      return {128.0f, 114.0f, 232.0f};  // Dreamy twilight lavender
    case Expression::Error:
      return {255.0f, 52.0f, 84.0f};  // Vivid coral-crimson
    case Expression::Thinking:
      return {76.0f, 192.0f, 255.0f};  // Electric sky-cyan (paired with violet aura)
    case Expression::Listening:
    case Expression::Speaking:
    case Expression::Idle:
    default:
      return {0.0f, 238.0f, 255.0f};  // Electric Cozmo cyan
  }
}

Rgb secondaryAccentFor(Expression expr) {
  switch (expr) {
    case Expression::Happy:
      return {255.0f, 218.0f, 64.0f};  // Warm celebratory gold
    case Expression::Listening:
      return {255.0f, 64.0f, 184.0f};  // Vivid neon magenta
    case Expression::Speaking:
      return {255.0f, 92.0f, 178.0f};  // Warm neon rose-pink
    case Expression::Thinking:
      return {154.0f, 82.0f, 255.0f};  // Deep electric violet
    case Expression::Working:
      return {0.0f, 210.0f, 255.0f};  // Crisp HUD cyan
    case Expression::ReviewNeeded:
      return {255.0f, 112.0f, 26.0f};  // Sunset orange
    case Expression::Sleepy:
      return {76.0f, 168.0f, 224.0f};  // Soft dreamy blue
    case Expression::Error:
      return {255.0f, 138.0f, 38.0f};  // Hot warning orange
    case Expression::Idle:
    default:
      return {28.0f, 172.0f, 255.0f};  // Deep turquoise-blue
  }
}

}  // namespace

void CyberBotFace::reset() {
  eye_open_l_ = 1.0f;
  eye_open_r_ = 1.0f;
  eye_scale_ = 1.0f;
  gaze_x_ = 0.0f;
  gaze_y_ = 0.0f;
  brow_slant_l_ = 0.0f;
  brow_slant_r_ = 0.0f;
  brow_raise_r_ = 0.0f;
  mouth_open_ = 0.0f;
  mouth_smile_ = 0.4f;
  color_r_ = 0.0f;
  color_g_ = 238.0f;
  color_b_ = 255.0f;
  blink_timer_ = 2.4f;
  blink_phase_ = 0.0f;
  double_blink_ = false;
  glance_timer_ = 1.6f;
  idle_gaze_x_ = 0.0f;
  idle_gaze_y_ = 0.0f;
  rng_step_ = 1u;
}

void CyberBotFace::updateBlinkAndGlance(const FaceState& state, float dt_sec,
                                        float& blink_factor) {
  blink_factor = 1.0f;
  const bool allow_blink = (state.expression != Expression::Sleepy &&
                            state.expression != Expression::Error &&
                            state.expression != Expression::Happy);

  if (!allow_blink) {
    blink_phase_ = 0.0f;
    return;
  }

  constexpr float kBlinkDuration = 0.17f;
  if (blink_phase_ > 0.0f) {
    blink_phase_ += dt_sec;
    const float u = clampf(blink_phase_ / kBlinkDuration, 0.0f, 1.0f);
    blink_factor = 1.0f - std::sin(u * kPi);
    if (blink_phase_ >= kBlinkDuration) {
      blink_phase_ = 0.0f;
      if (double_blink_) {
        double_blink_ = false;
        blink_timer_ = 0.12f;
      } else {
        ++rng_step_;
        const float r = hash01(rng_step_ * 7919u + (state.now_ms >> 6));
        blink_timer_ = 2.4f + r * 3.2f;
        double_blink_ = (hash01(rng_step_ * 104729u) > 0.78f);
      }
    }
  } else {
    blink_timer_ -= dt_sec;
    if (blink_timer_ <= 0.0f) {
      blink_phase_ = 0.001f;
    }
  }

  if (state.expression == Expression::Idle) {
    glance_timer_ -= dt_sec;
    if (glance_timer_ <= 0.0f) {
      ++rng_step_;
      const float r1 = hash01(rng_step_ * 3571u + 13u);
      const float r2 = hash01(rng_step_ * 6133u + 29u);
      const float r3 = hash01(rng_step_ * 9187u + 47u);
      if (r1 < 0.35f) {
        idle_gaze_x_ = 0.0f;
        idle_gaze_y_ = 0.0f;
      } else {
        idle_gaze_x_ = (r2 * 2.0f - 1.0f) * 0.75f;
        idle_gaze_y_ = (r3 * 2.0f - 1.0f) * 0.35f;
      }
      glance_timer_ = 1.6f + r1 * 2.6f;
    }
  }
}

void CyberBotFace::drawEye(M5Canvas& canvas, float cx, float cy, float w, float h,
                           float open, float slant, float raise, const Rgb& accent,
                           Expression expr, float t_sec, bool is_right,
                           bool compact) {
  const uint16_t kDarkMask = rgb565(4, 6, 12);
  const Rgb sec = secondaryAccentFor(expr);
  const float eff_h = std::max(compact ? 3.0f : 5.0f, h * clampf(open, 0.06f, 1.25f));
  const float y_shift = -raise * h * 0.14f;
  const float ey = cy + y_shift;

  // Error expression: vivid glowing coral-crimson X eyes with hot orange-white cores.
  if (expr == Expression::Error) {
    const float jitter =
        (std::sin(t_sec * 37.0f) > 0.85f) ? (is_right ? 1.5f : -1.5f) : 0.0f;
    const float half_w = w * 0.36f;
    const float half_h = h * 0.32f;
    const float thick = std::max(3.0f, w * 0.17f);
    const uint16_t glow = scaleRgb565(accent, 0.36f);
    const uint16_t main_c = to565(accent);
    const uint16_t hot = blendRgb565(sec, {255.0f, 244.0f, 212.0f}, 0.65f);

    drawThickLine(canvas, cx - half_w + jitter, ey - half_h,
                  cx + half_w + jitter, ey + half_h, thick + (compact ? 2.5f : 6.0f),
                  glow);
    drawThickLine(canvas, cx + half_w + jitter, ey - half_h,
                  cx - half_w + jitter, ey + half_h, thick + (compact ? 2.5f : 6.0f),
                  glow);
    drawThickLine(canvas, cx - half_w + jitter, ey - half_h,
                  cx + half_w + jitter, ey + half_h, thick, main_c);
    drawThickLine(canvas, cx + half_w + jitter, ey - half_h,
                  cx - half_w + jitter, ey + half_h, thick, main_c);
    drawThickLine(canvas, cx - half_w * 0.72f + jitter, ey - half_h * 0.72f,
                  cx + half_w * 0.72f + jitter, ey + half_h * 0.72f,
                  std::max(1.5f, thick * 0.38f), hot);
    drawThickLine(canvas, cx + half_w * 0.72f + jitter, ey - half_h * 0.72f,
                  cx - half_w * 0.72f + jitter, ey + half_h * 0.72f,
                  std::max(1.5f, thick * 0.38f), hot);
    return;
  }

  // Happy expression: true glowing curved upward crescent arcs (^ ^) — zero dark mask!
  if (expr == Expression::Happy && open > 0.35f) {
    const float r_out_f = std::max(5.0f, w * 0.48f);
    const float thick = std::max(compact ? 3.0f : 6.0f, w * 0.22f);
    const float r_in_f = std::max(2.0f, r_out_f - thick);
    const int32_t icx = static_cast<int32_t>(std::round(cx));
    const int32_t icy = static_cast<int32_t>(std::round(ey + eff_h * 0.14f));
    const int32_t ro = static_cast<int32_t>(std::round(r_out_f));
    const int32_t ri = static_cast<int32_t>(std::round(r_in_f));
    const int32_t r_mid = (ro + ri) / 2;
    const int32_t cap_r = std::max<int32_t>(2, (ro - ri) / 2);

    // Outer bloom arc + bright main crescent + glossy white core highlight.
    if (!compact) {
      canvas.fillArc(icx, icy, ro + 4, std::max<int32_t>(1, ri - 4), 192.0f, 348.0f,
                     scaleRgb565(lerpRgb(accent, sec, 0.35f), 0.24f));
      canvas.fillArc(icx, icy, ro + 2, std::max<int32_t>(1, ri - 2), 194.0f, 346.0f,
                     scaleRgb565(accent, 0.45f));
    }
    canvas.fillArc(icx, icy, ro, ri, 196.0f, 344.0f, to565(accent));
    // Rounded end caps for smooth plush crescent tips.
    const float a0 = 196.0f * (kPi / 180.0f);
    const float a1 = 344.0f * (kPi / 180.0f);
    canvas.fillCircle(icx + static_cast<int32_t>(std::round(std::cos(a0) * r_mid)),
                      icy + static_cast<int32_t>(std::round(std::sin(a0) * r_mid)),
                      cap_r, to565(accent));
    canvas.fillCircle(icx + static_cast<int32_t>(std::round(std::cos(a1) * r_mid)),
                      icy + static_cast<int32_t>(std::round(std::sin(a1) * r_mid)),
                      cap_r, to565(accent));
    // Crisp specular arc glint along upper crest.
    const int32_t hi_o = ro - std::max<int32_t>(1, cap_r / 2);
    const int32_t hi_i = std::max<int32_t>(1, hi_o - std::max<int32_t>(1, cap_r / 2));
    canvas.fillArc(icx, icy, hi_o, hi_i, 218.0f, 292.0f, rgb565(245, 255, 255));
    return;
  }

  const float radius = std::min(w, eff_h) * 0.38f;
  const int32_t x0 = static_cast<int32_t>(std::round(cx - w * 0.5f));
  const int32_t y0 = static_cast<int32_t>(std::round(ey - eff_h * 0.5f));
  const int32_t iw = std::max<int32_t>(4, static_cast<int32_t>(std::round(w)));
  const int32_t ih = std::max<int32_t>(3, static_cast<int32_t>(std::round(eff_h)));
  const int32_t ir = std::max<int32_t>(1, static_cast<int32_t>(std::round(radius)));

  // Multi-layered rich colored bloom halo.
  const int32_t g_wide = std::max<int32_t>(2, static_cast<int32_t>(std::round(w * 0.13f)));
  const int32_t g_mid = std::max<int32_t>(1, static_cast<int32_t>(std::round(w * 0.065f)));
  if (!compact) {
    const uint16_t bloom_outer = scaleRgb565(lerpRgb(accent, sec, 0.35f), 0.22f);
    const uint16_t bloom_mid = scaleRgb565(accent, 0.44f);
    canvas.fillRoundRect(x0 - g_wide, y0 - g_wide, iw + g_wide * 2,
                         ih + g_wide * 2, ir + g_wide, bloom_outer);
    canvas.fillRoundRect(x0 - g_mid, y0 - g_mid, iw + g_mid * 2,
                         ih + g_mid * 2, ir + g_mid, bloom_mid);
  } else {
    canvas.fillRoundRect(x0 - g_mid, y0 - g_mid, iw + g_mid * 2,
                         ih + g_mid * 2, ir + g_mid, scaleRgb565(accent, 0.34f));
  }

  // Deep saturated outer rim + vibrant luminous eye body.
  canvas.fillRoundRect(x0, y0, iw, ih, ir, to565(accent));

  // Inner bright glowing core + lower bounce-light gradient when eye is open.
  if (ih >= (compact ? 8 : 16)) {
    const int32_t pad_x = std::max<int32_t>(2, iw / 9);
    const int32_t pad_y = std::max<int32_t>(2, ih / 9);
    const uint16_t body_hi = blendRgb565(accent, {245.0f, 255.0f, 255.0f}, 0.24f);
    canvas.fillRoundRect(x0 + pad_x, y0 + pad_y,
                         std::max<int32_t>(2, iw - pad_x * 2),
                         std::max<int32_t>(2, ih - pad_y * 2),
                         std::max<int32_t>(1, ir - pad_x / 2), body_hi);

    // Lower bounce-light crescent highlight for glossy EVE/Cozmo depth.
    if (!compact && ih >= 22) {
      const uint16_t bounce_c = blendRgb565(accent, lerpRgb(sec, {255.0f, 255.0f, 255.0f}, 0.5f), 0.55f);
      const int32_t bw = std::max<int32_t>(4, iw * 48 / 100);
      const int32_t bh = std::max<int32_t>(3, ih * 15 / 100);
      canvas.fillRoundRect(x0 + (iw - bw) / 2, y0 + ih - bh - std::max<int32_t>(3, ih / 12),
                           bw, bh, bh / 2, bounce_c);
    }

    // Crisp upper-left glossy specular catchlight pill + secondary pinpoint gleam.
    const uint16_t spec_c = rgb565(255, 255, 255);
    const int32_t sw = std::max<int32_t>(3, static_cast<int32_t>(std::round(w * 0.26f)));
    const int32_t sh = std::max<int32_t>(2, static_cast<int32_t>(std::round(eff_h * 0.19f)));
    const int32_t sx = x0 + static_cast<int32_t>(std::round(w * 0.17f));
    const int32_t sy = y0 + static_cast<int32_t>(std::round(eff_h * 0.13f));
    canvas.fillRoundRect(sx, sy, sw, sh, std::max<int32_t>(1, sh / 2), spec_c);

    if (!compact && ih >= 24) {
      canvas.fillCircle(x0 + iw * 74 / 100, y0 + ih * 64 / 100,
                        std::max<int32_t>(1, iw / 18), spec_c);
    }
  }

  // Working expression: horizontal bright scanning pupil glint inside eye.
  if (expr == Expression::Working && ih >= 10) {
    const float scan = 0.5f + 0.5f * std::sin(t_sec * 4.2f);
    const int32_t scan_y = y0 + static_cast<int32_t>(std::round(lerpf(ih * 0.35f, ih * 0.72f, scan)));
    canvas.drawLine(x0 + 3, scan_y, x0 + iw - 3, scan_y, rgb565(235, 255, 245));
  }

  // Sculpted angled top eyelids for Working / ReviewNeeded / Thinking.
  if (std::fabs(slant) > 0.04f) {
    const float drop_inner = std::max(0.0f, slant) * eff_h * 0.44f;
    const float drop_outer = std::max(0.0f, -slant) * eff_h * 0.42f;
    const float left_drop = is_right ? drop_inner : drop_outer;
    const float right_drop = is_right ? drop_outer : drop_inner;
    const int32_t lx = x0 - g_wide - 2;
    const int32_t rx = x0 + iw + g_wide + 2;
    const int32_t ty = y0 - g_wide - 2;
    const int32_t ly = y0 + static_cast<int32_t>(std::round(left_drop));
    const int32_t ry = y0 + static_cast<int32_t>(std::round(right_drop));
    canvas.fillTriangle(lx, ty, rx, ty, lx, ly, kDarkMask);
    canvas.fillTriangle(rx, ty, rx, ry, lx, ly, kDarkMask);
  }

  // Sleepy heavy dreamy top droop with soft twilight lash edge.
  if (expr == Expression::Sleepy) {
    const float droop = 0.48f + 0.08f * std::sin(t_sec * 1.4f);
    const int32_t lid_h = static_cast<int32_t>(std::round(eff_h * droop));
    canvas.fillRect(x0 - g_wide - 2, y0 - g_wide - 2, iw + g_wide * 2 + 4,
                    lid_h + g_wide + 2, kDarkMask);
    drawThickLine(canvas, static_cast<float>(x0 + 2), static_cast<float>(y0 + lid_h),
                  static_cast<float>(x0 + iw - 2), static_cast<float>(y0 + lid_h),
                  compact ? 1.5f : 2.5f, blendRgb565(accent, {255.0f, 255.0f, 255.0f}, 0.35f));
  }

  // Expressive floating eyebrows (bright secondary/accent tint).
  if (is_right && raise > 0.25f) {
    const float lift = std::max(3.0f, h * 0.14f) + raise * std::max(1.5f, h * 0.06f);
    const float brow_y = ey - eff_h * 0.5f - lift;
    const float brow_thick = std::max(2.0f, w * 0.085f);
    const float tilt = std::max(1.0f, h * 0.045f);
    const uint16_t brow_c = blendRgb565(accent, sec, 0.35f);
    drawThickLine(canvas, cx - w * 0.42f, brow_y + tilt,
                  cx + w * 0.38f, brow_y - tilt * 0.8f, brow_thick, brow_c);
  } else if (!is_right && expr == Expression::ReviewNeeded) {
    // Expressive slightly lowered/tilted left brow on ReviewNeeded.
    const float brow_y = ey - eff_h * 0.5f - std::max(2.0f, h * 0.09f);
    const float brow_thick = std::max(2.0f, w * 0.08f);
    drawThickLine(canvas, cx - w * 0.38f, brow_y - h * 0.02f,
                  cx + w * 0.40f, brow_y + h * 0.06f, brow_thick, to565(sec));
  }
}

void CyberBotFace::drawMouth(M5Canvas& canvas, float cx, float cy, float scale,
                             const Rgb& accent, Expression expr,
                             float smooth_audio, float t_sec, bool compact) {
  const Rgb sec = secondaryAccentFor(expr);
  const uint16_t main_c = to565(accent);
  const uint16_t dim_c = scaleRgb565(accent, 0.35f);

  switch (expr) {
    case Expression::Listening: {
      // Vivid multi-color neon cyan -> magenta -> gold gradient equalizer pill bars!
      const int bars = compact ? 5 : 7;
      const float spacing = (compact ? 6.5f : 13.5f) * scale;
      const float bar_w = std::max(2.0f, (compact ? 3.5f : 6.8f) * scale);
      const float max_h = (compact ? 14.0f : 32.0f) * scale;
      const float base_h = (compact ? 3.5f : 6.5f) * scale;
      const float half = static_cast<float>(bars - 1) * 0.5f;

      for (int i = 0; i < bars; ++i) {
        const float u = static_cast<float>(i) / std::max(1.0f, static_cast<float>(bars - 1));
        const float dist = std::fabs(static_cast<float>(i) - half) / std::max(1.0f, half);
        const float env = 1.0f - dist * 0.52f;
        const float wave = 0.5f + 0.5f * std::sin(t_sec * 9.5f + static_cast<float>(i) * 1.15f);
        const float level = smooth_audio * (0.55f + 0.45f * wave) + 0.16f * wave;
        const float bh = clampf(base_h + level * env * max_h, base_h, max_h);
        const float bx = cx + (static_cast<float>(i) - half) * spacing;
        const int32_t ix = static_cast<int32_t>(std::round(bx - bar_w * 0.5f));
        const int32_t iy = static_cast<int32_t>(std::round(cy - bh * 0.5f));
        const int32_t iw = std::max<int32_t>(2, static_cast<int32_t>(std::round(bar_w)));
        const int32_t ih = std::max<int32_t>(2, static_cast<int32_t>(std::round(bh)));
        const int32_t ir = iw / 2;

        // Smooth neon gradient: electric cyan outer -> neon magenta/pink center -> gold highlights.
        const Rgb bar_rgb = lerpRgb(accent, sec, 1.0f - dist * 0.85f + 0.12f * std::sin(t_sec * 3.0f + u * 4.0f));
        if (!compact) {
          canvas.fillRoundRect(ix - 1, iy - 1, iw + 2, ih + 2, ir + 1, scaleRgb565(bar_rgb, 0.34f));
        }
        canvas.fillRoundRect(ix, iy, iw, ih, ir, to565(bar_rgb));
        if (!compact && ih >= 12) {
          canvas.fillRoundRect(ix + 1, iy + 2, std::max<int32_t>(1, iw - 2),
                               std::max<int32_t>(2, ih / 3), 1,
                               blendRgb565(bar_rgb, {255.0f, 255.0f, 255.0f}, 0.65f));
        }
      }
      break;
    }

    case Expression::Speaking: {
      // Expressive neon voice mouth with warm rose-pink inner resonance core!
      const float pulse =
          smooth_audio * (0.72f + 0.28f * std::sin(t_sec * 24.0f));
      const float mw = (compact ? 16.0f : 44.0f + pulse * 18.0f) * scale;
      const float mh =
          std::max(compact ? 3.5f : 6.0f,
                   (compact ? 4.0f + pulse * 10.0f : 9.0f + pulse * 26.0f) * scale);
      const int32_t ix = static_cast<int32_t>(std::round(cx - mw * 0.5f));
      const int32_t iy = static_cast<int32_t>(std::round(cy - mh * 0.5f));
      const int32_t iw = std::max<int32_t>(4, static_cast<int32_t>(std::round(mw)));
      const int32_t ih = std::max<int32_t>(3, static_cast<int32_t>(std::round(mh)));
      const int32_t ir = std::min(iw, ih) / 2;
      if (!compact) {
        canvas.fillRoundRect(ix - 3, iy - 3, iw + 6, ih + 6, ir + 3, scaleRgb565(accent, 0.35f));
      }
      canvas.fillRoundRect(ix, iy, iw, ih, ir, main_c);
      if (ih > (compact ? 5 : 10)) {
        const int32_t inner_h = std::max<int32_t>(2, ih * 42 / 100);
        canvas.fillRoundRect(ix + iw / 5, iy + (ih - inner_h) / 2,
                             std::max<int32_t>(2, iw * 3 / 5), inner_h,
                             inner_h / 2, blendRgb565(sec, {255.0f, 235.0f, 245.0f}, 0.35f));
      }
      break;
    }

    case Expression::Thinking: {
      // Three vibrant colorful bouncing dots (cyan, electric violet, mint).
      const float spacing = (compact ? 8.5f : 20.0f) * scale;
      const float base_r = std::max(2.0f, (compact ? 2.5f : 5.4f) * scale);
      const Rgb dot_colors[3] = {
          {0.0f, 238.0f, 255.0f},
          {176.0f, 102.0f, 255.0f},
          {48.0f, 255.0f, 210.0f},
      };
      for (int i = 0; i < 3; ++i) {
        const float phase = t_sec * 4.2f - static_cast<float>(i) * 0.9f;
        const float bounce = std::sin(phase);
        const float dy = -std::max(0.0f, bounce) * (compact ? 3.5f : 8.5f) * scale;
        const float bright = 0.58f + 0.42f * (0.5f + 0.5f * bounce);
        const float dx = (static_cast<float>(i) - 1.0f) * spacing;
        const int32_t px = static_cast<int32_t>(std::round(cx + dx));
        const int32_t py = static_cast<int32_t>(std::round(cy + dy));
        const int32_t pr = std::max<int32_t>(1, static_cast<int32_t>(std::round(base_r * (0.85f + 0.25f * bright))));
        if (!compact) {
          canvas.fillCircle(px, py, pr + 2, scaleRgb565(dot_colors[i], 0.30f * bright));
        }
        canvas.fillCircle(px, py, pr, scaleRgb565(dot_colors[i], bright));
        if (!compact && pr >= 4) {
          canvas.fillCircle(px - 1, py - 1, 1, rgb565(255, 255, 255));
        }
      }
      break;
    }

    case Expression::Working: {
      // Sleek dual-tone neon progress bar + rotating dual-tone mini gear glint.
      const float bar_w = (compact ? 26.0f : 74.0f) * scale;
      const float bar_h = std::max(3.0f, (compact ? 3.5f : 7.5f) * scale);
      const int32_t bx = static_cast<int32_t>(std::round(cx - bar_w * 0.5f));
      const int32_t by = static_cast<int32_t>(std::round(cy - bar_h * 0.5f));
      const int32_t ibw = static_cast<int32_t>(std::round(bar_w));
      const int32_t ibh = static_cast<int32_t>(std::round(bar_h));
      canvas.fillRoundRect(bx, by, ibw, ibh, ibh / 2, scaleRgb565(sec, 0.22f));
      canvas.drawRoundRect(bx, by, ibw, ibh, ibh / 2, scaleRgb565(sec, 0.55f));

      const float scan = 0.5f + 0.5f * std::sin(t_sec * 3.2f);
      const int32_t seg_w = std::max<int32_t>(6, ibw * 40 / 100);
      const int32_t seg_x = bx + static_cast<int32_t>(std::round(scan * static_cast<float>(ibw - seg_w)));
      canvas.fillRoundRect(seg_x, by, seg_w, ibh, ibh / 2, main_c);
      canvas.fillRoundRect(seg_x + seg_w / 4, by + 1, std::max<int32_t>(2, seg_w / 2),
                           std::max<int32_t>(1, ibh - 2), 1, rgb565(220, 255, 240));

      if (!compact) {
        const float gx = cx + bar_w * 0.5f + 16.0f * scale;
        const float gr = 6.2f * scale;
        const float ang0 = t_sec * 2.8f;
        const uint16_t gear_c = to565(sec);
        for (int k = 0; k < 6; ++k) {
          const float a = ang0 + static_cast<float>(k) * (kTwoPi / 6.0f);
          drawThickLine(canvas, gx + std::cos(a) * (gr * 0.45f),
                        cy + std::sin(a) * (gr * 0.45f),
                        gx + std::cos(a) * (gr * 1.35f),
                        cy + std::sin(a) * (gr * 1.35f), std::max(1.5f, 2.4f * scale), gear_c);
        }
        canvas.fillCircle(static_cast<int32_t>(std::round(gx)),
                          static_cast<int32_t>(std::round(cy)),
                          static_cast<int32_t>(std::round(gr * 0.65f)), main_c);
        canvas.fillCircle(static_cast<int32_t>(std::round(gx)),
                          static_cast<int32_t>(std::round(cy)),
                          static_cast<int32_t>(std::round(gr * 0.28f)), rgb565(4, 6, 12));
      }
      break;
    }

    case Expression::Sleepy: {
      const float breath = 0.5f + 0.5f * std::sin(t_sec * 1.4f);
      const int32_t r = std::max<int32_t>(2, static_cast<int32_t>(std::round((compact ? 2.5f : 5.5f + breath * 2.0f) * scale)));
      canvas.fillCircle(static_cast<int32_t>(std::round(cx)),
                        static_cast<int32_t>(std::round(cy)), r + 1, scaleRgb565(accent, 0.25f));
      canvas.drawCircle(static_cast<int32_t>(std::round(cx)),
                        static_cast<int32_t>(std::round(cy)), r, blendRgb565(accent, sec, 0.4f));
      break;
    }

    case Expression::Error: {
      const float mw = (compact ? 16.0f : 44.0f) * scale;
      const float amp = (compact ? 2.0f : 4.5f) * scale;
      const float thick = std::max(2.0f, (compact ? 2.0f : 4.2f) * scale);
      const int segs = 8;
      float px = cx - mw * 0.5f;
      float py = cy + amp * 0.4f;
      for (int i = 1; i <= segs; ++i) {
        const float u = static_cast<float>(i) / static_cast<float>(segs);
        const float nx = cx - mw * 0.5f + mw * u;
        const float ny = cy + std::sin(u * kTwoPi * 1.5f + t_sec * 6.0f) * amp;
        drawThickLine(canvas, px, py, nx, ny, thick, blendRgb565(accent, sec, u));
        px = nx;
        py = ny;
      }
      break;
    }

    case Expression::Happy: {
      // Cheerful glowing wide smile arc with warm rosy-gold inner glow!
      const int32_t r_out = std::max<int32_t>(5, static_cast<int32_t>(std::round((compact ? 8.5f : 24.0f) * scale)));
      const int32_t r_in = std::max<int32_t>(2, r_out - static_cast<int32_t>(std::round((compact ? 3.0f : 6.0f) * scale)));
      const int32_t arc_y = static_cast<int32_t>(std::round(cy - r_out * 0.42f));
      if (!compact) {
        canvas.fillArc(static_cast<int32_t>(std::round(cx)), arc_y, r_out + 2,
                       std::max<int32_t>(1, r_in - 2), 18.0f, 162.0f, scaleRgb565(sec, 0.40f));
      }
      canvas.fillArc(static_cast<int32_t>(std::round(cx)), arc_y, r_out, r_in,
                     20.0f, 160.0f, main_c);
      if (!compact && r_in >= 6) {
        canvas.fillArc(static_cast<int32_t>(std::round(cx)), arc_y, r_in - 1,
                       std::max<int32_t>(1, r_in - 5), 42.0f, 138.0f, rgb565(255, 112, 174));
      }
      break;
    }

    case Expression::ReviewNeeded: {
      const float mw = (compact ? 12.0f : 28.0f) * scale;
      const float thick = std::max(2.0f, (compact ? 2.2f : 4.5f) * scale);
      drawThickLine(canvas, cx - mw * 0.5f, cy + (compact ? 1.0f : 2.0f) * scale,
                    cx + mw * 0.5f, cy - (compact ? 1.0f : 3.0f) * scale,
                    thick, blendRgb565(accent, sec, 0.25f));
      break;
    }

    case Expression::Idle:
    default: {
      const int32_t r_out = std::max<int32_t>(5, static_cast<int32_t>(std::round((compact ? 7.0f : 19.0f) * scale)));
      const int32_t r_in = std::max<int32_t>(2, r_out - static_cast<int32_t>(std::round((compact ? 2.2f : 4.5f) * scale)));
      const int32_t arc_y = static_cast<int32_t>(std::round(cy - r_out * 0.55f));
      if (!compact) {
        canvas.fillArc(static_cast<int32_t>(std::round(cx)), arc_y, r_out + 1,
                       std::max<int32_t>(1, r_in - 1), 32.0f, 148.0f, dim_c);
      }
      canvas.fillArc(static_cast<int32_t>(std::round(cx)), arc_y, r_out, r_in,
                     35.0f, 145.0f, blendRgb565(accent, {255.0f, 255.0f, 255.0f}, 0.20f));
      break;
    }
  }
}

void CyberBotFace::render(M5Canvas& canvas, const FaceState& state, float dt_sec,
                          float smooth_audio) {
  const int32_t w = canvas.width();
  const int32_t h = canvas.height();
  if (w <= 0 || h <= 0) return;

  const bool compact = state.compact_mode || (h < 110);
  const bool portrait = !compact && (h > w * 1.15f);
  const float t_sec = static_cast<float>(state.now_ms) * 0.001f;

  // Target expression kinematics.
  float t_open_l = 1.0f;
  float t_open_r = 1.0f;
  float t_scale = 1.0f;
  float t_gaze_x = 0.0f;
  float t_gaze_y = 0.0f;
  float t_slant_l = 0.0f;
  float t_slant_r = 0.0f;
  float t_raise_r = 0.0f;

  switch (state.expression) {
    case Expression::Idle:
      t_gaze_x = idle_gaze_x_;
      t_gaze_y = idle_gaze_y_;
      break;
    case Expression::Sleepy:
      t_open_l = 0.58f;
      t_open_r = 0.58f;
      t_gaze_y = 0.35f;
      break;
    case Expression::Listening:
      t_open_l = 1.12f;
      t_open_r = 1.12f;
      t_scale = 1.06f + smooth_audio * 0.06f;
      break;
    case Expression::Thinking:
      t_open_l = 0.92f;
      t_open_r = 0.98f;
      t_gaze_x = std::sin(t_sec * 1.45f) * 0.85f;
      t_gaze_y = -0.35f + std::sin(t_sec * 2.9f) * 0.20f;
      t_raise_r = 0.42f;
      break;
    case Expression::Working:
      t_open_l = 0.74f;
      t_open_r = 0.74f;
      t_slant_l = 0.42f;
      t_slant_r = 0.42f;
      t_gaze_x = std::sin(t_sec * 2.8f) * 0.65f;
      t_gaze_y = 0.12f;
      break;
    case Expression::Speaking:
      t_open_l = 1.02f;
      t_open_r = 1.02f;
      t_scale = 1.0f + smooth_audio * 0.04f;
      break;
    case Expression::ReviewNeeded:
      t_open_l = 0.92f;
      t_open_r = 1.12f;
      t_slant_l = 0.25f;
      t_raise_r = 1.0f;
      t_gaze_x = 0.22f;
      t_gaze_y = -0.18f;
      break;
    case Expression::Happy:
      t_open_l = 0.95f;
      t_open_r = 0.95f;
      t_gaze_y = -0.15f;
      break;
    case Expression::Error:
      t_open_l = 1.0f;
      t_open_r = 1.0f;
      break;
  }

  float blink_factor = 1.0f;
  updateBlinkAndGlance(state, dt_sec, blink_factor);

  const float kMorphSpeed = 10.0f;
  eye_open_l_ = expLerp(eye_open_l_, t_open_l, kMorphSpeed, dt_sec);
  eye_open_r_ = expLerp(eye_open_r_, t_open_r, kMorphSpeed, dt_sec);
  eye_scale_ = expLerp(eye_scale_, t_scale, kMorphSpeed, dt_sec);
  gaze_x_ = expLerp(gaze_x_, t_gaze_x, 7.5f, dt_sec);
  gaze_y_ = expLerp(gaze_y_, t_gaze_y, 7.5f, dt_sec);
  brow_slant_l_ = expLerp(brow_slant_l_, t_slant_l, kMorphSpeed, dt_sec);
  brow_slant_r_ = expLerp(brow_slant_r_, t_slant_r, kMorphSpeed, dt_sec);
  brow_raise_r_ = expLerp(brow_raise_r_, t_raise_r, kMorphSpeed, dt_sec);

  const Rgb target_c = targetAccentFor(state.expression);
  color_r_ = expLerp(color_r_, target_c.r, 8.0f, dt_sec);
  color_g_ = expLerp(color_g_, target_c.g, 8.0f, dt_sec);
  color_b_ = expLerp(color_b_, target_c.b, 8.0f, dt_sec);
  const Rgb accent{color_r_, color_g_, color_b_};
  const Rgb sec = secondaryAccentFor(state.expression);

  // Rich dark obsidian-indigo backdrop with subtle radial mood aura!
  canvas.fillScreen(rgb565(4, 6, 12));

  const float breath_y =
      std::sin(t_sec * (state.expression == Expression::Sleepy ? 1.4f : 2.3f)) *
      (compact ? 1.2f : 3.6f);

  float face_cx = static_cast<float>(w) * 0.5f;
  float eye_cy = static_cast<float>(h) * 0.44f + breath_y;
  float eye_w = 62.0f;
  float eye_h = 74.0f;
  float eye_sep = 64.0f;
  float mouth_cx = face_cx;
  float mouth_cy = static_cast<float>(h) * 0.77f + breath_y * 0.5f;
  float scale = 1.0f;

  if (!compact) {
    if (portrait) {
      scale = std::min(static_cast<float>(w) / 264.0f, static_cast<float>(h) / 212.0f);
      eye_w = 62.0f * scale * eye_scale_;
      eye_h = 74.0f * scale * eye_scale_;
      eye_sep = 60.0f * scale;
      const float mid_y = static_cast<float>(h) * 0.48f;
      eye_cy = mid_y - 18.0f * scale + breath_y;
      mouth_cy = mid_y + 56.0f * scale + breath_y * 0.4f;
    } else {
      scale = std::min(static_cast<float>(w) / 320.0f, static_cast<float>(h) / 212.0f);
      eye_w = 62.0f * scale * eye_scale_;
      eye_h = 74.0f * scale * eye_scale_;
      eye_sep = 66.0f * scale;
      eye_cy = static_cast<float>(h) * 0.43f + breath_y;
      mouth_cy = static_cast<float>(h) * 0.77f + breath_y * 0.4f;
    }
  } else {
    const bool wide_compact = (w >= h * 2);
    scale = std::min(static_cast<float>(w) / (wide_compact ? 180.0f : 80.0f),
                     static_cast<float>(h) / 64.0f);
    eye_w = 22.0f * scale * eye_scale_;
    eye_h = 26.0f * scale * eye_scale_;
    eye_sep = 19.0f * scale;
    eye_cy = static_cast<float>(h) * 0.42f + breath_y;
    mouth_cy = static_cast<float>(h) * 0.80f;
  }

  // Sleek neon mood-colored outer screen frame & ambient glow (keeps eye canvas pure obsidian so eyelids never show seams!).
  if (!compact) {
    const int32_t rim_r = std::max<int32_t>(8, static_cast<int32_t>(std::round(16.0f * scale)));
    const float glow_p =
        0.55f + 0.25f * std::sin(t_sec * 2.4f) +
        ((state.expression == Expression::Listening || state.expression == Expression::Speaking)
             ? smooth_audio * 0.25f
             : 0.0f);
    const Rgb rim_rgb = lerpRgb(accent, sec, 0.50f);
    canvas.drawRoundRect(2, 2, w - 4, h - 4, rim_r, scaleRgb565(rim_rgb, 0.24f * glow_p));
    canvas.drawRoundRect(3, 3, w - 6, h - 6, std::max<int32_t>(4, rim_r - 1),
                         scaleRgb565(accent, 0.42f * glow_p));
  }

  // Error subtle crimson glitch scanbars in background.
  if (state.expression == Expression::Error && !compact) {
    const float gy1 = std::fmod(t_sec * 75.0f, static_cast<float>(h - 12)) + 6.0f;
    const float gy2 = std::fmod(t_sec * 110.0f + 40.0f, static_cast<float>(h - 12)) + 6.0f;
    canvas.fillRect(6, static_cast<int32_t>(gy1), w - 12, 2, scaleRgb565(accent, 0.28f));
    canvas.fillRect(14, static_cast<int32_t>(gy2), w - 28, 2, scaleRgb565(sec, 0.24f));
  }

  // Working sleek glowing HUD corner brackets framing the face.
  if (state.expression == Expression::Working && !compact) {
    const int32_t pad = std::max<int32_t>(6, static_cast<int32_t>(std::round(10.0f * scale)));
    const int32_t arm = std::max<int32_t>(8, static_cast<int32_t>(std::round(16.0f * scale)));
    const uint16_t hud_c = scaleRgb565(sec, 0.72f);
    canvas.drawLine(pad, pad, pad + arm, pad, hud_c);
    canvas.drawLine(pad, pad, pad, pad + arm, hud_c);
    canvas.drawLine(w - pad - arm, pad, w - pad, pad, hud_c);
    canvas.drawLine(w - pad, pad, w - pad, pad + arm, hud_c);
    canvas.drawLine(pad, h - pad, pad + arm, h - pad, hud_c);
    canvas.drawLine(pad, h - pad - arm, pad, h - pad, hud_c);
    canvas.drawLine(w - pad - arm, h - pad, w - pad, h - pad, hud_c);
    canvas.drawLine(w - pad, h - pad - arm, w - pad, h - pad, hud_c);
  }

  const float max_gaze_x =
      std::max(0.0f, (static_cast<float>(w) * 0.5f) - (eye_sep + eye_w * 0.62f + 4.0f));
  const float gx_px = clampf(gaze_x_ * (compact ? 4.0f : 14.0f) * scale,
                             -max_gaze_x, max_gaze_x);
  const float gy_px = gaze_y_ * (compact ? 3.0f : 10.0f) * scale;

  drawEye(canvas, face_cx - eye_sep + gx_px, eye_cy + gy_px, eye_w, eye_h,
          eye_open_l_ * blink_factor, brow_slant_l_, 0.0f, accent,
          state.expression, t_sec, false, compact);
  drawEye(canvas, face_cx + eye_sep + gx_px, eye_cy + gy_px, eye_w, eye_h,
          eye_open_r_ * blink_factor, brow_slant_r_, brow_raise_r_, accent,
          state.expression, t_sec, true, compact);

  // Warm rosy glowing blush cheeks drawn AFTER eyes so they always shine cleanly!
  if (!compact && (state.expression == Expression::Happy ||
                   state.expression == Expression::Speaking ||
                   state.expression == Expression::Listening)) {
    const float blush_i = (state.expression == Expression::Happy) ? 0.90f : 0.55f;
    const Rgb pink{255.0f, 84.0f, 168.0f};
    const float cw = 20.0f * scale;
    const float ch = 8.5f * scale;
    const float cy_b = eye_cy + eye_h * ((state.expression == Expression::Happy) ? 0.42f : 0.58f);
    const float cx_l = std::max(cw * 0.6f + 6.0f, face_cx - eye_sep - eye_w * 0.34f + gx_px * 0.4f);
    const float cx_r = std::min(static_cast<float>(w) - cw * 0.6f - 6.0f,
                                face_cx + eye_sep + eye_w * 0.34f + gx_px * 0.4f);
    const int32_t icw = std::max<int32_t>(4, static_cast<int32_t>(std::round(cw)));
    const int32_t ich = std::max<int32_t>(3, static_cast<int32_t>(std::round(ch)));
    canvas.fillRoundRect(static_cast<int32_t>(std::round(cx_l - cw * 0.5f)),
                         static_cast<int32_t>(std::round(cy_b - ch * 0.5f)),
                         icw, ich, ich / 2, scaleRgb565(pink, blush_i));
    canvas.fillRoundRect(static_cast<int32_t>(std::round(cx_r - cw * 0.5f)),
                         static_cast<int32_t>(std::round(cy_b - ch * 0.5f)),
                         icw, ich, ich / 2, scaleRgb565(pink, blush_i));
  }

  drawMouth(canvas, mouth_cx + gx_px * 0.25f, mouth_cy, scale, accent,
            state.expression, smooth_audio, t_sec, compact);

  // Expression-specific vibrant ambient sparkles, orbiting motes & alerts.
  if (state.expression == Expression::ReviewNeeded) {
    const float pulse = 0.55f + 0.45f * std::sin(t_sec * 5.2f);
    const float br = (compact ? 8.0f : 15.0f) * scale;
    const float bx = compact
                         ? std::min(static_cast<float>(w) - br - 3.0f,
                                    face_cx + eye_sep + eye_w * 1.05f)
                         : (portrait ? std::min(static_cast<float>(w) - br - 6.0f,
                                                face_cx + eye_sep * 0.85f)
                                     : (static_cast<float>(w) - 29.0f * scale));
    const float by = compact
                         ? (static_cast<float>(h) * 0.30f)
                         : (portrait ? std::max(br + 8.0f, eye_cy - eye_h * 1.55f)
                                     : (32.0f * scale));
    const Rgb amber{255.0f, 192.0f, 38.0f};
    if (bx + br < static_cast<float>(w) - 1.0f && by - br > 1.0f) {
      canvas.fillCircle(static_cast<int32_t>(std::round(bx)),
                        static_cast<int32_t>(std::round(by)),
                        static_cast<int32_t>(std::round(br * (1.22f + 0.18f * pulse))),
                        scaleRgb565(sec, 0.28f * pulse));
      canvas.fillCircle(static_cast<int32_t>(std::round(bx)),
                        static_cast<int32_t>(std::round(by)),
                        static_cast<int32_t>(std::round(br)),
                        scaleRgb565(amber, 0.25f));
      canvas.drawCircle(static_cast<int32_t>(std::round(bx)),
                        static_cast<int32_t>(std::round(by)),
                        static_cast<int32_t>(std::round(br)),
                        scaleRgb565(amber, 0.78f + 0.22f * pulse));
      drawExclamationGlyph(canvas, bx, by, br * 1.15f, rgb565(255, 232, 128));
    }
  } else if (state.expression == Expression::Sleepy) {
    const int count = compact ? 2 : 3;
    for (int i = 0; i < count; ++i) {
      const float phase = std::fmod(t_sec * 0.38f + static_cast<float>(i) * 0.33f, 1.0f);
      const float zsize = (compact ? 5.0f : 9.0f + phase * 8.0f) * scale;
      const float base_zx = compact
                                ? (face_cx + eye_sep + 10.0f * scale)
                                : (portrait ? (face_cx + eye_sep * 0.35f)
                                            : (face_cx + eye_sep + 34.0f * scale));
      const float zx = clampf(
          base_zx + phase * (compact ? 8.0f : 22.0f) * scale +
              std::sin(phase * kTwoPi) * (compact ? 1.5f : 4.0f) * scale,
          zsize + 3.0f, static_cast<float>(w) - zsize - 4.0f);
      const float zy = eye_cy - (portrait ? eye_h * 0.45f : 0.0f) -
                       phase * (compact ? 16.0f : 52.0f) * scale;
      const float alpha = std::sin(phase * kPi);
      if (alpha > 0.12f && zy > zsize + 2.0f) {
        drawGlyphZ(canvas, zx, zy, zsize, std::max(1.5f, zsize * 0.22f),
                   blendRgb565(accent, sec, phase));
      }
    }
  } else if (state.expression == Expression::Happy && !compact) {
    // Vibrant gold & white 4-point starburst sparkles!
    const float spark = 0.5f + 0.5f * std::sin(t_sec * 6.0f);
    const float sr = (5.5f + spark * 4.0f) * scale;
    const uint16_t gold_c = to565(sec);
    const uint16_t white_c = rgb565(255, 255, 255);
    const float sx_l = std::max(sr + 5.0f, face_cx - eye_sep - eye_w * 0.78f);
    const float sx_r = std::min(static_cast<float>(w) - sr - 5.0f,
                                face_cx + eye_sep + eye_w * 0.78f);
    const float sy = portrait ? (eye_cy - eye_h * 0.85f) : (eye_cy - eye_h * 0.42f);
    drawSparkle4(canvas, sx_l, sy, sr, gold_c, white_c);
    drawSparkle4(canvas, sx_r, sy + 4.0f * scale, sr * 0.85f, to565(accent), white_c);
  } else if (state.expression == Expression::Thinking && !compact) {
    // Orbiting neon violet/cyan sparkles above right.
    const float sr = 4.5f * scale;
    const float ox = std::min(static_cast<float>(w) - sr - 8.0f,
                              portrait ? (face_cx + eye_sep * 0.75f) : (face_cx + eye_sep + eye_w * 0.78f));
    const float oy = std::max(sr + 8.0f, portrait ? (eye_cy - eye_h * 1.15f) : (eye_cy - eye_h * 0.55f));
    drawSparkle4(canvas, ox, oy + std::sin(t_sec * 4.5f) * 3.0f * scale,
                 sr, to565(sec), rgb565(255, 255, 255));
  } else if (state.expression == Expression::Idle && !compact) {
    // Two gentle ambient cyan/turquoise star motes floating softly.
    const float m_r = std::max(1.5f, 2.2f * scale);
    const float mx1 = std::max(10.0f, face_cx - eye_sep - eye_w * 0.82f);
    const float my1 = std::max(10.0f, eye_cy - eye_h * 0.52f + std::sin(t_sec * 1.7f) * 4.0f * scale);
    const float mx2 = std::min(static_cast<float>(w) - 10.0f, face_cx + eye_sep + eye_w * 0.82f);
    const float my2 = std::min(static_cast<float>(h) - 10.0f, mouth_cy + std::cos(t_sec * 1.4f) * 4.0f * scale);
    canvas.fillCircle(static_cast<int32_t>(mx1), static_cast<int32_t>(my1),
                      static_cast<int32_t>(m_r), scaleRgb565(accent, 0.55f));
    canvas.fillCircle(static_cast<int32_t>(mx2), static_cast<int32_t>(my2),
                      static_cast<int32_t>(m_r), scaleRgb565(sec, 0.45f));
  }
}

}  // namespace marvin::faces
