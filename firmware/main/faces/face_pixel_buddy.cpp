#include "face_pixel_buddy.hpp"

namespace marvin::faces {

using namespace detail;

namespace {

Rgb pixelAccentFor(Expression expr) {
  switch (expr) {
    case Expression::Happy:
      return {68.0f, 255.0f, 214.0f};  // Vibrant arcade mint-cyan
    case Expression::ReviewNeeded:
      return {88.0f, 240.0f, 255.0f};  // Crisp electric cyan (with gold badge)
    case Expression::Sleepy:
      return {136.0f, 142.0f, 242.0f};  // Pastel twilight lavender
    case Expression::Error:
      return {255.0f, 64.0f, 92.0f};  // Vivid coral-red
    case Expression::Working:
      return {64.0f, 248.0f, 188.0f};  // Electric lime-cyan
    case Expression::Thinking:
      return {88.0f, 224.0f, 255.0f};  // Electric sky-cyan
    case Expression::Idle:
    case Expression::Listening:
    case Expression::Speaking:
    default:
      return {56.0f, 242.0f, 255.0f};  // Vibrant 16-bit electric cyan
  }
}

}  // namespace

void PixelBuddyFace::reset() {
  blink_timer_ = 2.8f;
  blink_phase_ = 0.0f;
  glance_timer_ = 2.0f;
  idle_gaze_x_ = 0;
  idle_gaze_y_ = 0;
  color_r_ = 56.0f;
  color_g_ = 242.0f;
  color_b_ = 255.0f;
  rng_step_ = 41u;
}

void PixelBuddyFace::render(M5Canvas& canvas, const FaceState& state,
                            float dt_sec, float smooth_audio) {
  const int32_t w = canvas.width();
  const int32_t h = canvas.height();
  if (w <= 0 || h <= 0) return;

  const bool compact = state.compact_mode || (h < 110);
  const bool portrait = !compact && (h > w * 1.15f);
  const float t_sec = static_cast<float>(state.now_ms) * 0.001f;

  bool is_blinking = false;
  if (state.expression != Expression::Sleepy &&
      state.expression != Expression::Error &&
      state.expression != Expression::Happy) {
    constexpr float kBlinkDur = 0.14f;
    if (blink_phase_ > 0.0f) {
      blink_phase_ += dt_sec;
      is_blinking = true;
      if (blink_phase_ >= kBlinkDur) {
        blink_phase_ = 0.0f;
        ++rng_step_;
        blink_timer_ = 2.5f + hash01(rng_step_ * 7103u + (state.now_ms >> 6)) * 3.0f;
      }
    } else {
      blink_timer_ -= dt_sec;
      if (blink_timer_ <= 0.0f) {
        blink_phase_ = 0.001f;
        is_blinking = true;
      }
    }
  } else {
    blink_phase_ = 0.0f;
  }

  if (state.expression == Expression::Idle) {
    glance_timer_ -= dt_sec;
    if (glance_timer_ <= 0.0f) {
      ++rng_step_;
      const float r = hash01(rng_step_ * 3917u + 19u);
      if (r < 0.45f) {
        idle_gaze_x_ = 0;
        idle_gaze_y_ = 0;
      } else if (r < 0.72f) {
        idle_gaze_x_ = -1;
        idle_gaze_y_ = 0;
      } else {
        idle_gaze_x_ = 1;
        idle_gaze_y_ = 0;
      }
      glance_timer_ = 1.8f + r * 2.4f;
    }
  }

  const Rgb target_c = pixelAccentFor(state.expression);
  color_r_ = expLerp(color_r_, target_c.r, 10.0f, dt_sec);
  color_g_ = expLerp(color_g_, target_c.g, 10.0f, dt_sec);
  color_b_ = expLerp(color_b_, target_c.b, 10.0f, dt_sec);
  const Rgb accent{color_r_, color_g_, color_b_};

  // Vibrant 16-bit arcade palette on deep midnight-violet backdrop!
  const uint16_t kBg = rgb565(11, 7, 30);
  const uint16_t kMain = to565(accent);
  const uint16_t kShadow = scaleRgb565(accent, 0.42f);
  const uint16_t kShine = rgb565(255, 255, 255);
  const uint16_t kBlush = rgb565(255, 92, 168);
  const uint16_t kBlushSoft = rgb565(184, 54, 126);
  const uint16_t kAmber = rgb565(255, 206, 48);
  const uint16_t kAmberHi = rgb565(255, 244, 168);
  const uint16_t kAmberDark = rgb565(168, 102, 16);
  const uint16_t kViolet = rgb565(172, 96, 255);
  const uint16_t kMint = rgb565(52, 255, 198);
  const uint16_t kMagenta = rgb565(255, 72, 192);
  const uint16_t kCoral = rgb565(255, 112, 74);

  uint16_t kFrame = rgb565(62, 54, 138);
  if (state.expression == Expression::ReviewNeeded) kFrame = kAmberDark;
  else if (state.expression == Expression::Error) kFrame = rgb565(146, 32, 54);
  else if (state.expression == Expression::Happy) kFrame = rgb565(42, 138, 124);
  else if (state.expression == Expression::Listening) kFrame = rgb565(126, 42, 128);

  canvas.fillScreen(kBg);

  // Strict integer virtual pixel block size adapted to orientation.
  const int32_t px = std::max<int32_t>(
      2, compact ? std::min(w / 26, h / 17)
                 : (portrait ? std::min(w / 28, h / 26)
                             : std::min(w / 36, h / 21)));

  int32_t bob_y = 0;
  int32_t glitch_x = 0;
  if (state.expression == Expression::Idle || state.expression == Expression::Happy) {
    bob_y = (std::sin(t_sec * 2.6f) > 0.45f) ? -1 : 0;
  } else if (state.expression == Expression::Error) {
    glitch_x = (std::sin(t_sec * 29.0f) > 0.78f) ? 1 : 0;
  }

  const int32_t origin_x = w / 2 + glitch_x * px;
  const int32_t origin_y = h / 2 + (compact ? 0 : px) + bob_y * px;

  auto pxRect = [&](int32_t gx, int32_t gy, int32_t gw, int32_t gh, uint16_t col) {
    canvas.fillRect(origin_x + gx * px, origin_y + gy * px, gw * px, gh * px, col);
  };

  // Neon arcade corner brackets + twinkling colorful pixel star motes (full mode).
  if (!compact) {
    const int32_t fw = (w / px) / 2 - 2;
    const int32_t fh_top = (origin_y / px) - 2;
    const int32_t fh_bot = ((h - origin_y) / px) - 2;
    pxRect(-fw, -fh_top, 3, 1, kFrame);
    pxRect(-fw, -fh_top, 1, 3, kFrame);
    pxRect(fw - 3, -fh_top, 3, 1, kFrame);
    pxRect(fw - 1, -fh_top, 1, 3, kFrame);
    pxRect(-fw, fh_bot - 1, 3, 1, kFrame);
    pxRect(-fw, fh_bot - 3, 1, 3, kFrame);
    pxRect(fw - 3, fh_bot - 1, 3, 1, kFrame);
    pxRect(fw - 1, fh_bot - 3, 1, 3, kFrame);

    // Subtle twinkling pixel star motes in outer margins.
    const int twinkle = static_cast<int>(t_sec * 2.5f) % 4;
    if (fw >= 14) {
      pxRect(-fw + 2, -fh_top + 4, 1, 1, (twinkle == 0) ? kShine : kViolet);
      pxRect(fw - 3, fh_bot - 5, 1, 1, (twinkle == 2) ? kAmber : kMint);
      if (fh_top >= 11) {
        pxRect(-fw + 3, fh_bot - 4, 1, 1, (twinkle == 1) ? kMagenta : kFrame);
      }
    }
  }

  int32_t gx_off = 0;
  int32_t gy_off = 0;
  if (state.expression == Expression::Idle) {
    gx_off = idle_gaze_x_;
    gy_off = idle_gaze_y_;
  } else if (state.expression == Expression::Thinking) {
    gx_off = 1;
    gy_off = -1;
  } else if (state.expression == Expression::Working) {
    const float s = std::sin(t_sec * 3.0f);
    gx_off = (s > 0.3f) ? 1 : ((s < -0.3f) ? -1 : 0);
  } else if (state.expression == Expression::ReviewNeeded) {
    gx_off = compact ? 0 : 1;
  }

  const int32_t lx = -9 + gx_off;
  const int32_t rx = 5 + gx_off;
  const int32_t ey = -5 + gy_off;

  auto drawNormalEye = [&](int32_t ex, int32_t y, int32_t ew, int32_t eh,
                           bool wide_sparkle) {
    if (is_blinking) {
      pxRect(ex, y + eh / 2, ew, 1, kMain);
      return;
    }
    pxRect(ex, y, ew, eh, kMain);
    pxRect(ex, y + eh - 1, ew, 1, kShadow);
    // Pure white glossy catchlight pixel + mint secondary pixel.
    pxRect(ex + 1, y + 1, 1, 1, kShine);
    if (ew >= 4 && eh >= 4) {
      pxRect(ex + ew - 2, y + eh - 2, 1, 1, wide_sparkle ? kShine : kMint);
    }
  };

  // --- EYES + EXPRESSIVE PIXEL BROWS + BLUSH CHEEKS ---
  switch (state.expression) {
    case Expression::Happy: {
      auto drawArch = [&](int32_t ex, int32_t y) {
        pxRect(ex, y + 2, 1, 2, kMain);
        pxRect(ex + 1, y + 1, 1, 1, kMain);
        pxRect(ex + 2, y, 2, 1, kShine);
        pxRect(ex + 4, y + 1, 1, 1, kMain);
        pxRect(ex + 5, y + 2, 1, 2, kMain);
      };
      drawArch(-10, -4);
      drawArch(4, -4);
      // Warm neon-pink pixel blush cheeks with bright pip!
      pxRect(-12, 1, 3, 1, kBlush);
      pxRect(-11, 1, 1, 1, kShine);
      pxRect(9, 1, 3, 1, kBlush);
      pxRect(10, 1, 1, 1, kShine);
      // Twinkling golden & white pixel cross-stars!
      if (!compact) {
        const bool phase = (static_cast<int>(t_sec * 3.0f) & 1) == 0;
        const int32_t sy = portrait ? (phase ? -12 : -11) : (phase ? -8 : -7);
        const int32_t sx_l = portrait ? -11 : -15;
        const int32_t sx_r = portrait ? 10 : 14;
        pxRect(sx_l, sy, 1, 3, kAmber);
        pxRect(sx_l - 1, sy + 1, 3, 1, kAmber);
        pxRect(sx_l, sy + 1, 1, 1, kShine);
        pxRect(sx_r, sy + 1, 1, 3, kMint);
        pxRect(sx_r - 1, sy + 2, 3, 1, kMint);
        pxRect(sx_r, sy + 2, 1, 1, kShine);
      }
      break;
    }

    case Expression::Sleepy: {
      pxRect(-10, -2, 5, 1, kMain);
      pxRect(-9, -1, 3, 1, kShadow);
      pxRect(5, -2, 5, 1, kMain);
      pxRect(6, -1, 3, 1, kShadow);
      pxRect(-11, 0, 2, 1, kBlushSoft);
      pxRect(9, 0, 2, 1, kBlushSoft);
      break;
    }

    case Expression::Error: {
      auto drawPixelX = [&](int32_t ex, int32_t y) {
        for (int i = 0; i < 5; ++i) {
          pxRect(ex + i, y + i, 1, 1, (i == 2) ? kAmber : kMain);
          pxRect(ex + (4 - i), y + i, 1, 1, (i == 2) ? kAmber : kMain);
        }
      };
      drawPixelX(-10, -5);
      drawPixelX(5, -5);
      // Cute animated cyan pixel sweatdrop beside right eye!
      const int32_t drop_y = -4 + (static_cast<int>(t_sec * 3.0f) % 2);
      const int32_t drop_x = portrait ? 11 : 12;
      pxRect(drop_x, drop_y, 1, 1, kShine);
      pxRect(drop_x - 1, drop_y + 1, 3, 2, rgb565(68, 224, 255));
      pxRect(drop_x, drop_y + 3, 1, 1, rgb565(68, 224, 255));
      break;
    }

    case Expression::Working: {
      // Focused lime-cyan eyes with determined pixel brow overhang!
      pxRect(-10 + gx_off, -5, 4, 1, kAmber);
      pxRect(-10 + gx_off, -4, 5, 1, kShadow);
      pxRect(-10 + gx_off, -3, 5, 2, kMain);
      pxRect(-9 + gx_off, -3, 1, 1, kShine);
      pxRect(6 + gx_off, -5, 4, 1, kAmber);
      pxRect(5 + gx_off, -4, 5, 1, kShadow);
      pxRect(5 + gx_off, -3, 5, 2, kMain);
      pxRect(6 + gx_off, -3, 1, 1, kShine);
      break;
    }

    case Expression::Listening: {
      // Wide sparkling 5x5 eyes + raised aqua brows + neon-pink blush!
      drawNormalEye(-10, -6, 5, 5, true);
      drawNormalEye(5, -6, 5, 5, true);
      pxRect(-9, -8, 3, 1, kMint);
      pxRect(6, -8, 3, 1, kMint);
      pxRect(-12, 0, 2, 1, kBlush);
      pxRect(10, 0, 2, 1, kBlush);
      break;
    }

    case Expression::ReviewNeeded: {
      drawNormalEye(-10 + gx_off, -5, 4, 4, false);
      drawNormalEye(4 + gx_off, -6, 5, 5, true);
      // Expressive tilted brows: lowered left + raised golden-amber right!
      pxRect(-10 + gx_off, -7, 4, 1, kShadow);
      pxRect(4 + gx_off, -8, 4, 1, kAmber);
      pxRect(8 + gx_off, -7, 1, 1, kAmberHi);
      break;
    }

    case Expression::Thinking: {
      drawNormalEye(lx, ey, 5, 5, false);
      drawNormalEye(rx, ey, 5, 5, false);
      // Quirky asymmetric violet pixel brows.
      pxRect(lx, ey - 2, 4, 1, kViolet);
      pxRect(rx + 1, ey - 3, 4, 1, kViolet);
      break;
    }

    case Expression::Speaking: {
      drawNormalEye(lx, ey, 5, 5, false);
      drawNormalEye(rx, ey, 5, 5, false);
      pxRect(-11, 0, 2, 1, kBlush);
      pxRect(9, 0, 2, 1, kBlush);
      break;
    }

    case Expression::Idle:
    default: {
      drawNormalEye(lx, ey, 5, 5, false);
      drawNormalEye(rx, ey, 5, 5, false);
      // Soft friendly rosy cheek pips!
      pxRect(-11, 0, 2, 1, kBlushSoft);
      pxRect(9, 0, 2, 1, kBlushSoft);
      break;
    }
  }

  // --- MOUTH / RAINBOW EQUALIZER / STATUS WIDGETS ---
  switch (state.expression) {
    case Expression::Listening: {
      // Multi-color rainbow/neon 5-column pixel equalizer (cyan -> mint -> gold -> coral -> magenta)!
      const uint16_t bar_cols[5] = {kMain, kMint, kAmber, kCoral, kMagenta};
      for (int i = 0; i < 5; ++i) {
        const float wave = 0.5f + 0.5f * std::sin(t_sec * 10.0f + static_cast<float>(i) * 1.3f);
        const float env = 1.0f - std::fabs(static_cast<float>(i) - 2.0f) * 0.22f;
        const float level = smooth_audio * (0.6f + 0.4f * wave) + 0.18f * wave;
        const int32_t bh = std::max<int32_t>(1, std::min<int32_t>(4, static_cast<int32_t>(std::round(level * env * 4.4f))));
        const int32_t bx = -7 + i * 3;
        pxRect(bx, 5 - bh, 2, bh, bar_cols[i]);
        if (bh >= 3) {
          pxRect(bx, 5 - bh, 2, 1, kShine);
        }
      }
      break;
    }

    case Expression::Speaking: {
      // Lively bouncing pixel speech mouth with vibrant pink inner tongue!
      const float open = smooth_audio * (0.7f + 0.3f * std::sin(t_sec * 22.0f));
      if (open < 0.15f) {
        pxRect(-3, 3, 6, 1, kMain);
      } else if (open < 0.45f) {
        pxRect(-3, 2, 6, 3, kMain);
        pxRect(-2, 3, 4, 1, kBlush);
      } else {
        pxRect(-4, 1, 8, 5, kMain);
        pxRect(-3, 2, 6, 3, kBg);
        pxRect(-2, 4, 4, 1, kBlush);
        pxRect(-1, 2, 2, 1, kShine);
      }
      break;
    }

    case Expression::Thinking: {
      pxRect(-2, 3, 4, 1, kMain);
      // 3 colorful hopping arcade pixel thought dots (cyan, violet, magenta)!
      const uint16_t dot_cols[3] = {kMain, kViolet, kMagenta};
      const int active = static_cast<int>(t_sec * 3.2f) % 3;
      const int32_t dot_x = portrait ? 3 : 10;
      const int32_t dot_y = compact ? -6 : (portrait ? -12 : -8);
      for (int i = 0; i < 3; ++i) {
        const int32_t dy = (i == active) ? -1 : 0;
        pxRect(dot_x + i * 3, dot_y + dy, 2, 2, (i == active) ? kShine : dot_cols[i]);
      }
      break;
    }

    case Expression::Working: {
      // Chunky neon cyan-mint-gold segmented pixel progress bar!
      const int32_t bar_x = -8;
      const int32_t bar_y = 3;
      const int32_t total = 16;
      pxRect(bar_x - 1, bar_y - 1, total + 2, 4, kFrame);
      pxRect(bar_x, bar_y, total, 2, kBg);
      const int32_t pos = static_cast<int32_t>(std::fmod(t_sec * 9.0f, static_cast<float>(total + 4))) - 4;
      for (int32_t i = 0; i < 6; ++i) {
        const int32_t cx_p = pos + i;
        if (cx_p >= 0 && cx_p < total) {
          const uint16_t seg_c = (i >= 5) ? kShine : ((i >= 3) ? kAmber : kMint);
          pxRect(bar_x + cx_p, bar_y, 1, 2, seg_c);
        }
      }
      break;
    }

    case Expression::Happy: {
      // Cheerful wide open pixel smile with rosy pink center!
      pxRect(-4, 2, 1, 1, kMain);
      pxRect(-3, 3, 6, 1, kMain);
      pxRect(3, 2, 1, 1, kMain);
      pxRect(-2, 4, 4, 1, kBlush);
      break;
    }

    case Expression::Sleepy: {
      const bool wide_o = std::sin(t_sec * 1.6f) > 0.2f;
      if (wide_o) {
        pxRect(-1, 2, 2, 2, kMain);
      } else {
        pxRect(-1, 3, 2, 1, kMain);
      }

      auto drawPixelZ = [&](int32_t zx, int32_t zy, int32_t sz, uint16_t col) {
        pxRect(zx, zy, sz, 1, col);
        for (int32_t k = 1; k < sz - 1; ++k) {
          pxRect(zx + (sz - 1 - k), zy + k, 1, 1, col);
        }
        pxRect(zx, zy + sz - 1, sz, 1, col);
      };

      const int step = static_cast<int>(t_sec * 2.0f) % 3;
      if (portrait) {
        drawPixelZ(4, -9 - (step == 0 ? 1 : 0), 3, (step == 0) ? kShine : kViolet);
        drawPixelZ(7, -13 - (step == 1 ? 1 : 0), 3, (step == 1) ? kShine : kMain);
        drawPixelZ(9, -18 - (step == 2 ? 1 : 0), 4, (step == 2) ? kShine : kMint);
      } else {
        drawPixelZ(10, -4 - (step == 0 ? 1 : 0), 3, (step == 0) ? kShine : kViolet);
        if (!compact) {
          drawPixelZ(13, -7 - (step == 1 ? 1 : 0), 3, (step == 1) ? kShine : kMain);
          drawPixelZ(15, -11 - (step == 2 ? 1 : 0), 4, (step == 2) ? kShine : kMint);
        }
      }
      break;
    }

    case Expression::ReviewNeeded: {
      pxRect(-2, 3, 3, 1, kMain);
      const int32_t bx = portrait ? 6 : 12;
      const int32_t by = compact ? -6 : (portrait ? -17 : -10);
      const bool pulse = std::sin(t_sec * 5.0f) > -0.2f;
      const uint16_t badge_bg = pulse ? kAmber : kAmberDark;
      // Vibrant golden-amber pixel badge with bright highlight edge!
      pxRect(bx, by, 5, 7, badge_bg);
      pxRect(bx - 1, by + 1, 7, 5, badge_bg);
      pxRect(bx, by, 3, 1, kAmberHi);
      const bool show_q = (static_cast<int>(t_sec * 0.35f) & 1) == 1;
      if (!show_q) {
        pxRect(bx + 2, by + 1, 1, 3, kBg);
        pxRect(bx + 2, by + 5, 1, 1, kBg);
      } else {
        pxRect(bx + 1, by + 1, 3, 1, kBg);
        pxRect(bx + 3, by + 2, 1, 1, kBg);
        pxRect(bx + 2, by + 3, 1, 1, kBg);
        pxRect(bx + 2, by + 5, 1, 1, kBg);
      }
      // Twinkling sparkle pip near badge.
      if (!compact) {
        pxRect(bx - 2, by, 1, 1, kShine);
      }
      break;
    }

    case Expression::Error: {
      pxRect(-5, 4, 2, 1, kMain);
      pxRect(-3, 3, 2, 1, kCoral);
      pxRect(-1, 4, 2, 1, kMain);
      pxRect(1, 3, 2, 1, kCoral);
      pxRect(3, 4, 2, 1, kMain);
      break;
    }

    case Expression::Idle:
    default: {
      pxRect(-3, 3, 1, 1, kMain);
      pxRect(-2, 4, 4, 1, kMint);
      pxRect(2, 3, 1, 1, kMain);
      break;
    }
  }
}

}  // namespace marvin::faces
