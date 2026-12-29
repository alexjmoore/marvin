#include "face_orb_wave.hpp"

namespace marvin::faces {

using namespace detail;

namespace {

void orbPaletteFor(Expression expr, Rgb& primary, Rgb& core, Rgb& outer_tint) {
  switch (expr) {
    case Expression::ReviewNeeded:
      primary = {255.0f, 186.0f, 32.0f};   // Blazing gold-amber
      core = {255.0f, 248.0f, 198.0f};     // Hot pale gold
      outer_tint = {255.0f, 92.0f, 24.0f}; // Warm sunset-orange plasma
      break;
    case Expression::Sleepy:
      primary = {112.0f, 108.0f, 210.0f};  // Twilight lavender-indigo
      core = {206.0f, 182.0f, 242.0f};     // Soft warm lavender
      outer_tint = {168.0f, 82.0f, 152.0f};// Soft rose-ember
      break;
    case Expression::Error:
      primary = {255.0f, 44.0f, 76.0f};    // Vivid crimson
      core = {255.0f, 224.0f, 196.0f};     // White-orange hot center
      outer_tint = {255.0f, 132.0f, 30.0f};// Fiery orange plasma
      break;
    case Expression::Happy:
      primary = {44.0f, 255.0f, 194.0f};   // Radiant aurora-mint
      core = {246.0f, 255.0f, 232.0f};     // Bright white-gold
      outer_tint = {255.0f, 214.0f, 52.0f};// Celebratory gold
      break;
    case Expression::Working:
      primary = {44.0f, 244.0f, 214.0f};   // Crisp emerald-cyan
      core = {232.0f, 255.0f, 250.0f};
      outer_tint = {44.0f, 152.0f, 255.0f};// Electric HUD blue
      break;
    case Expression::Listening:
      primary = {24.0f, 232.0f, 255.0f};   // Luminous electric cyan
      core = {236.0f, 252.0f, 255.0f};
      outer_tint = {255.0f, 62.0f, 188.0f};// Vivid neon magenta
      break;
    case Expression::Speaking:
      primary = {36.0f, 240.0f, 236.0f};   // Vibrant aqua-cyan
      core = {242.0f, 255.0f, 255.0f};
      outer_tint = {255.0f, 84.0f, 192.0f};// Hot plasma pink-magenta
      break;
    case Expression::Thinking:
      primary = {42.0f, 218.0f, 255.0f};   // Electric sky-cyan
      core = {234.0f, 248.0f, 255.0f};
      outer_tint = {164.0f, 76.0f, 255.0f};// Deep neon violet
      break;
    case Expression::Idle:
    default:
      primary = {24.0f, 224.0f, 255.0f};   // Luminous cyan
      core = {228.0f, 252.0f, 255.0f};
      outer_tint = {98.0f, 72.0f, 248.0f}; // Cosmic indigo-violet
      break;
  }
}

}  // namespace

void OrbWaveFace::reset() {
  core_scale_ = 1.0f;
  ring_energy_ = 0.25f;
  spin_angle_ = 0.0f;
  color_r_ = 24.0f;
  color_g_ = 224.0f;
  color_b_ = 255.0f;
  core_r_ = 228.0f;
  core_g_ = 252.0f;
  core_b_ = 255.0f;
}

void OrbWaveFace::render(M5Canvas& canvas, const FaceState& state, float dt_sec,
                         float smooth_audio) {
  const int32_t w = canvas.width();
  const int32_t h = canvas.height();
  if (w <= 0 || h <= 0) return;

  const bool compact = state.compact_mode || (h < 110);
  const bool portrait = !compact && (h > w * 1.15f);
  const float t_sec = static_cast<float>(state.now_ms) * 0.001f;

  Rgb target_primary{}, target_core{}, outer_tint{};
  orbPaletteFor(state.expression, target_primary, target_core, outer_tint);

  color_r_ = expLerp(color_r_, target_primary.r, 7.5f, dt_sec);
  color_g_ = expLerp(color_g_, target_primary.g, 7.5f, dt_sec);
  color_b_ = expLerp(color_b_, target_primary.b, 7.5f, dt_sec);
  core_r_ = expLerp(core_r_, target_core.r, 7.5f, dt_sec);
  core_g_ = expLerp(core_g_, target_core.g, 7.5f, dt_sec);
  core_b_ = expLerp(core_b_, target_core.b, 7.5f, dt_sec);

  const Rgb primary{color_r_, color_g_, color_b_};
  const Rgb core{core_r_, core_g_, core_b_};

  float t_scale = 1.0f;
  float t_energy = 0.25f;
  float spin_speed = 36.0f;

  switch (state.expression) {
    case Expression::Idle:
      t_scale = 0.94f + 0.08f * std::sin(t_sec * 1.6f);
      t_energy = 0.25f;
      spin_speed = 28.0f;
      break;
    case Expression::Sleepy:
      t_scale = 0.76f + 0.05f * std::sin(t_sec * 0.9f);
      t_energy = 0.14f;
      spin_speed = 12.0f;
      break;
    case Expression::Listening:
      t_scale = 1.02f + smooth_audio * 0.22f;
      t_energy = 0.58f + smooth_audio * 0.42f;
      spin_speed = 54.0f;
      break;
    case Expression::Speaking:
      t_scale = 0.98f + smooth_audio * 0.28f + 0.05f * std::sin(t_sec * 18.0f) * smooth_audio;
      t_energy = 0.62f + smooth_audio * 0.38f;
      spin_speed = 68.0f;
      break;
    case Expression::Thinking:
      t_scale = 0.88f + 0.06f * std::sin(t_sec * 4.0f);
      t_energy = 0.68f;
      spin_speed = 124.0f;
      break;
    case Expression::Working:
      t_scale = 0.86f + 0.05f * std::sin(t_sec * 5.5f);
      t_energy = 0.76f;
      spin_speed = 148.0f;
      break;
    case Expression::ReviewNeeded:
      t_scale = 0.96f + 0.10f * std::sin(t_sec * 4.8f);
      t_energy = 0.88f;
      spin_speed = 62.0f;
      break;
    case Expression::Happy:
      t_scale = 1.04f + 0.08f * std::sin(t_sec * 3.8f);
      t_energy = 0.75f;
      spin_speed = 76.0f;
      break;
    case Expression::Error:
      t_scale = 0.90f + 0.08f * std::sin(t_sec * 16.0f);
      t_energy = 0.92f;
      spin_speed = -98.0f;
      break;
  }

  core_scale_ = expLerp(core_scale_, t_scale, 10.0f, dt_sec);
  ring_energy_ = expLerp(ring_energy_, t_energy, 8.0f, dt_sec);
  spin_angle_ = std::fmod(spin_angle_ + spin_speed * dt_sec + 360.0f, 360.0f);

  // Deep cosmic space-indigo backdrop + multi-color aurora radial glow!
  canvas.fillScreen(rgb565(4, 5, 14));

  const float cx = static_cast<float>(w) * 0.5f;
  const float cy = static_cast<float>(h) * 0.5f;
  const int32_t icx = static_cast<int32_t>(std::round(cx));
  const int32_t icy = static_cast<int32_t>(std::round(cy));
  const float base_r = std::min(static_cast<float>(w), static_cast<float>(h)) *
                       (compact ? 0.22f : (portrait ? 0.205f : 0.19f));
  const float orb_r = base_r * core_scale_;
  const float max_ring_r = std::min(static_cast<float>(w), static_cast<float>(h)) * 0.465f;

  // Ambient multi-color cosmic aura behind the orb.
  drawRadialAura(canvas, cx, cy, max_ring_r, outer_tint,
                 (state.expression == Expression::Sleepy) ? 0.65f : 1.05f);

  // Subtle orbiting ambient star motes in outer space margins (full mode).
  if (!compact) {
    for (int m = 0; m < 4; ++m) {
      const float a = t_sec * (0.28f + 0.08f * static_cast<float>(m)) + static_cast<float>(m) * 1.57f;
      const float rx = std::min(static_cast<float>(w) * 0.44f, max_ring_r * 1.25f);
      const float ry = std::min(static_cast<float>(h) * 0.43f, max_ring_r * 1.25f);
      const float mx = cx + std::cos(a) * rx;
      const float my = cy + std::sin(a) * ry;
      const float tw = 0.45f + 0.55f * std::sin(t_sec * 3.5f + static_cast<float>(m) * 2.1f);
      const Rgb mote_c = (m % 2 == 0) ? primary : outer_tint;
      canvas.fillCircle(static_cast<int32_t>(std::round(mx)),
                        static_cast<int32_t>(std::round(my)),
                        (tw > 0.75f) ? 2 : 1, scaleRgb565(mote_c, tw));
    }
  }

  // Wide compact decorative dual-tone horizon wave lines flanking the centered orb.
  if (compact && w >= h * 2) {
    const float gap = base_r * 1.9f;
    const float side_w = std::max(8.0f, (static_cast<float>(w) * 0.5f) - gap - 10.0f);
    const uint16_t h_dim = scaleRgb565(outer_tint, 0.42f);
    const uint16_t h_mid = scaleRgb565(primary, 0.85f);
    canvas.drawLine(static_cast<int32_t>(std::round(cx - gap - side_w)), icy,
                    static_cast<int32_t>(std::round(cx - gap)), icy, h_dim);
    canvas.drawLine(static_cast<int32_t>(std::round(cx + gap)), icy,
                    static_cast<int32_t>(std::round(cx + gap + side_w)), icy, h_dim);
    const float active_w = side_w * clampf(0.28f + smooth_audio * 0.72f, 0.25f, 1.0f);
    canvas.drawLine(static_cast<int32_t>(std::round(cx - gap - active_w)), icy,
                    static_cast<int32_t>(std::round(cx - gap)), icy, h_mid);
    canvas.drawLine(static_cast<int32_t>(std::round(cx + gap)), icy,
                    static_cast<int32_t>(std::round(cx + gap + active_w)), icy, h_mid);
  }

  // --- OUTER EXPRESSION-SPECIFIC AURORA / PLASMA RINGS ---
  switch (state.expression) {
    case Expression::Listening: {
      // Expanding dual-tone cyan & neon-magenta concentric rings + vibrant starburst spikes!
      for (int i = 0; i < 3; ++i) {
        const float phase = std::fmod(t_sec * 0.95f + static_cast<float>(i) * 0.333f, 1.0f);
        const float rr = std::min(max_ring_r, orb_r * (1.22f + phase * (0.88f + smooth_audio * 0.32f)));
        const float alpha = (1.0f - phase) * (0.45f + 0.55f * smooth_audio);
        if (alpha > 0.08f) {
          const Rgb ring_c = (i % 2 == 0) ? primary : outer_tint;
          canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(rr)),
                            scaleRgb565(ring_c, alpha));
        }
      }
      if (!compact) {
        const int ticks = 16;
        const float r_in = orb_r * 1.42f;
        for (int i = 0; i < ticks; ++i) {
          const float u = static_cast<float>(i) / static_cast<float>(ticks);
          const float a = u * kTwoPi + t_sec * 0.65f;
          const float wave = 0.5f + 0.5f * std::sin(t_sec * 11.0f + static_cast<float>(i) * 1.4f);
          const float len = std::min(max_ring_r - r_in,
                                     base_r * (0.14f + (smooth_audio * 0.42f + 0.08f) * wave));
          if (len > 1.0f) {
            const Rgb spike_c = neonSpectrum(u + t_sec * 0.15f);
            drawThickLine(canvas, cx + std::cos(a) * r_in, cy + std::sin(a) * r_in,
                          cx + std::cos(a) * (r_in + len), cy + std::sin(a) * (r_in + len),
                          std::max(1.6f, base_r * 0.06f),
                          scaleRgb565(spike_c, 0.60f + 0.40f * wave));
          }
        }
      }
      break;
    }

    case Expression::Speaking: {
      // Dual-layered oscillating harmonic plasma waves (outer cyan + inner magenta-gold)!
      const int segs = compact ? 24 : 36;
      const float r_base = std::min(max_ring_r * 0.82f, orb_r * 1.48f);
      const float amp = base_r * (0.13f + smooth_audio * 0.32f);
      float prev_x = 0.0f, prev_y = 0.0f;
      float prev2_x = 0.0f, prev2_y = 0.0f;
      for (int i = 0; i <= segs; ++i) {
        const float u = static_cast<float>(i) / static_cast<float>(segs);
        const float a = u * kTwoPi;
        const float mod1 = std::sin(a * 5.0f + t_sec * 11.0f) * 0.55f +
                           std::cos(a * 3.0f - t_sec * 7.5f) * 0.45f;
        const float mod2 = std::cos(a * 4.0f - t_sec * 9.5f) * 0.65f +
                           std::sin(a * 6.0f + t_sec * 6.0f) * 0.35f;
        const float rr1 = clampf(r_base + mod1 * amp, orb_r * 1.10f, max_ring_r);
        const float rr2 = clampf(r_base * 0.90f + mod2 * amp * 0.7f, orb_r * 1.05f, max_ring_r);
        const float px1 = cx + std::cos(a) * rr1;
        const float py1 = cy + std::sin(a) * rr1;
        const float px2 = cx + std::cos(a) * rr2;
        const float py2 = cy + std::sin(a) * rr2;
        if (i > 0) {
          if (!compact) {
            drawThickLine(canvas, prev2_x, prev2_y, px2, py2,
                          std::max(1.2f, base_r * 0.05f), scaleRgb565(outer_tint, 0.75f));
          }
          drawThickLine(canvas, prev_x, prev_y, px1, py1,
                        std::max(1.6f, base_r * 0.08f),
                        to565(lerpRgb(primary, outer_tint, 0.25f + 0.25f * std::sin(a * 2.0f + t_sec * 4.0f))));
        }
        prev_x = px1; prev_y = py1;
        prev2_x = px2; prev2_y = py2;
      }
      canvas.drawCircle(
          icx, icy,
          static_cast<int32_t>(std::round(std::min(max_ring_r, orb_r * (1.88f + smooth_audio * 0.20f)))),
          scaleRgb565(outer_tint, 0.35f));
      break;
    }

    case Expression::Thinking: {
      // Dual-helix counter-rotating neon cyan & electric-violet comet arcs!
      const int32_t r1_out = static_cast<int32_t>(std::round(std::min(max_ring_r * 0.80f, orb_r * 1.48f)));
      const int32_t r1_in = std::max<int32_t>(1, r1_out - (compact ? 2 : 4));
      const int32_t r2_out = static_cast<int32_t>(std::round(std::min(max_ring_r - 2.0f, orb_r * 1.88f)));
      const int32_t r2_in = std::max<int32_t>(1, r2_out - (compact ? 2 : 4));

      canvas.drawCircle(icx, icy, r1_out - 1, scaleRgb565(primary, 0.18f));
      canvas.drawCircle(icx, icy, r2_out - 1, scaleRgb565(outer_tint, 0.20f));

      canvas.fillArc(icx, icy, r1_out, r1_in, spin_angle_, spin_angle_ + 100.0f,
                     to565(primary));
      canvas.fillArc(icx, icy, r1_out, r1_in, spin_angle_ + 180.0f,
                     spin_angle_ + 255.0f, scaleRgb565(primary, 0.55f));

      const float rev = 360.0f - std::fmod(spin_angle_ * 0.78f, 360.0f);
      canvas.fillArc(icx, icy, r2_out, r2_in, rev, rev + 88.0f, to565(outer_tint));
      canvas.fillArc(icx, icy, r2_out, r2_in, rev + 180.0f, rev + 245.0f,
                     scaleRgb565(outer_tint, 0.55f));

      // Bright comet heads on both helices!
      const float rad1 = (spin_angle_ + 100.0f) * (kPi / 180.0f);
      canvas.fillCircle(
          static_cast<int32_t>(std::round(cx + std::cos(rad1) * static_cast<float>(r1_out))),
          static_cast<int32_t>(std::round(cy + std::sin(rad1) * static_cast<float>(r1_out))),
          compact ? 2 : 4, rgb565(255, 255, 255));
      const float rad2 = rev * (kPi / 180.0f);
      canvas.fillCircle(
          static_cast<int32_t>(std::round(cx + std::cos(rad2) * static_cast<float>(r2_out))),
          static_cast<int32_t>(std::round(cy + std::sin(rad2) * static_cast<float>(r2_out))),
          compact ? 2 : 3, blendRgb565(outer_tint, {255.0f, 255.0f, 255.0f}, 0.70f));
      break;
    }

    case Expression::Working: {
      // Emerald-cyan 12-segment glowing HUD telemetry progress ring!
      const int segs = 12;
      const float r_ring = std::min(max_ring_r, orb_r * 1.72f);
      const int active = static_cast<int>(t_sec * 10.0f) % segs;
      for (int i = 0; i < segs; ++i) {
        const float a0 = static_cast<float>(i) * (360.0f / static_cast<float>(segs)) + 4.0f;
        const float a1 = a0 + (360.0f / static_cast<float>(segs)) - 10.0f;
        const int dist = (active - i + segs) % segs;
        const float bright = (dist < 5) ? (1.0f - static_cast<float>(dist) * 0.18f) : 0.20f;
        const int32_t ro = static_cast<int32_t>(std::round(r_ring));
        const int32_t ri = std::max<int32_t>(1, ro - (compact ? 2 : 5));
        const Rgb seg_c = (dist == 0) ? core : lerpRgb(primary, outer_tint, static_cast<float>(dist) / 6.0f);
        canvas.fillArc(icx, icy, ro, ri, a0, a1, scaleRgb565(seg_c, bright));
      }
      const int32_t r_in = static_cast<int32_t>(std::round(orb_r * 1.32f));
      canvas.fillArc(icx, icy, r_in, std::max<int32_t>(1, r_in - (compact ? 1 : 3)),
                     spin_angle_, spin_angle_ + 115.0f, to565(core));
      break;
    }

    case Expression::ReviewNeeded: {
      // Blazing amber-gold & sunset-orange expanding beacon pulse rings + bold framing brackets!
      for (int i = 0; i < 2; ++i) {
        const float phase = std::fmod(t_sec * 0.85f + static_cast<float>(i) * 0.5f, 1.0f);
        const float rr = std::min(max_ring_r, orb_r * (1.22f + phase * 1.15f));
        const float alpha = (1.0f - phase) * 0.90f;
        if (alpha > 0.08f) {
          canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(rr)),
                            scaleRgb565(lerpRgb(primary, outer_tint, phase), alpha));
          if (!compact) {
            canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(rr)) + 1,
                              scaleRgb565(outer_tint, alpha * 0.45f));
          }
        }
      }
      const int32_t br = static_cast<int32_t>(std::round(std::min(max_ring_r * 0.88f, orb_r * 1.56f)));
      const int32_t bri = std::max<int32_t>(1, br - (compact ? 2 : 5));
      canvas.fillArc(icx, icy, br, bri, 325.0f, 395.0f, to565(primary));
      canvas.fillArc(icx, icy, br, bri, 145.0f, 215.0f, to565(primary));
      break;
    }

    case Expression::Error: {
      // Fractured crimson & fiery-orange plasma glitch arcs!
      const float jx = (std::sin(t_sec * 33.0f) > 0.65f) ? std::max(1.5f, base_r * 0.11f) : 0.0f;
      const int32_t r1 = static_cast<int32_t>(std::round(std::min(max_ring_r * 0.80f, orb_r * 1.50f)));
      const int32_t r2 = static_cast<int32_t>(std::round(std::min(max_ring_r - jx, orb_r * 1.88f)));
      canvas.fillArc(icx + static_cast<int32_t>(jx), icy, r1,
                     std::max<int32_t>(1, r1 - (compact ? 2 : 4)),
                     spin_angle_, spin_angle_ + 68.0f, to565(primary));
      canvas.fillArc(icx - static_cast<int32_t>(jx), icy, r1,
                     std::max<int32_t>(1, r1 - (compact ? 2 : 4)),
                     spin_angle_ + 135.0f, spin_angle_ + 210.0f, to565(outer_tint));
      canvas.fillArc(icx, icy + static_cast<int32_t>(jx * 0.5f), r2,
                     std::max<int32_t>(1, r2 - (compact ? 1 : 3)),
                     360.0f - spin_angle_, 440.0f - spin_angle_,
                     scaleRgb565(primary, 0.78f));
      break;
    }

    case Expression::Sleepy: {
      // Soft twilight lavender breathing halo rings.
      const float r1 = std::min(max_ring_r * 0.82f, orb_r * (1.42f + 0.08f * std::sin(t_sec * 0.9f)));
      const float r2 = std::min(max_ring_r, orb_r * (1.80f + 0.08f * std::cos(t_sec * 0.9f)));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r1)),
                        scaleRgb565(primary, 0.45f));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r2)),
                        scaleRgb565(outer_tint, 0.25f));
      break;
    }

    case Expression::Happy: {
      // Celebratory mint-gold double harmonic rings + 4 bright starburst sparkles!
      const float r1 = std::min(max_ring_r * 0.80f, orb_r * (1.42f + 0.10f * std::sin(t_sec * 3.8f)));
      const float r2 = std::min(max_ring_r - 4.0f, orb_r * (1.82f + 0.12f * std::cos(t_sec * 3.8f)));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r1)),
                        scaleRgb565(primary, 0.78f));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r2)),
                        scaleRgb565(outer_tint, 0.65f));
      for (int i = 0; i < 4; ++i) {
        const float a = (spin_angle_ * (kPi / 180.0f)) + static_cast<float>(i) * (kPi * 0.5f);
        const float sx = cx + std::cos(a) * r2;
        const float sy = cy + std::sin(a) * r2;
        if (!compact) {
          drawSparkle4(canvas, sx, sy, std::max(2.5f, base_r * 0.16f),
                       to565((i % 2 == 0) ? outer_tint : primary), rgb565(255, 255, 255));
        } else {
          canvas.fillCircle(static_cast<int32_t>(std::round(sx)),
                            static_cast<int32_t>(std::round(sy)), 2, to565(outer_tint));
        }
      }
      break;
    }

    case Expression::Idle:
    default: {
      // Breathing dual-tone aurora halo rings (cyan + cosmic violet) + 2 orbiting star motes!
      const float breath = std::sin(t_sec * 1.6f);
      const float r1 = std::min(max_ring_r * 0.78f, orb_r * (1.45f + 0.10f * breath));
      const float r2 = std::min(max_ring_r - 2.0f, orb_r * (1.86f + 0.12f * std::sin(t_sec * 1.6f - 0.8f)));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r1)),
                        scaleRgb565(primary, 0.62f));
      canvas.drawCircle(icx, icy, static_cast<int32_t>(std::round(r2)),
                        scaleRgb565(outer_tint, 0.45f));
      const float a1 = spin_angle_ * (kPi / 180.0f);
      canvas.fillCircle(static_cast<int32_t>(std::round(cx + std::cos(a1) * r1)),
                        static_cast<int32_t>(std::round(cy + std::sin(a1) * r1)),
                        compact ? 2 : 3, rgb565(255, 255, 255));
      const float a2 = -a1 * 0.65f + 2.2f;
      canvas.fillCircle(static_cast<int32_t>(std::round(cx + std::cos(a2) * r2)),
                        static_cast<int32_t>(std::round(cy + std::sin(a2) * r2)),
                        compact ? 1 : 3, to565(outer_tint));
      break;
    }
  }

  // --- MULTI-STOP LUMINOUS AURORA / PLASMA ORB CORE ---
  const float lum = (state.expression == Expression::Sleepy) ? 0.72f : 1.0f;
  const int32_t r_halo2 = std::max<int32_t>(2, static_cast<int32_t>(std::round(std::min(max_ring_r, orb_r * 1.42f))));
  const int32_t r_halo1 = std::max<int32_t>(2, static_cast<int32_t>(std::round(std::min(max_ring_r, orb_r * 1.18f))));
  const int32_t r_body = std::max<int32_t>(2, static_cast<int32_t>(std::round(orb_r)));
  const int32_t r_mid = std::max<int32_t>(1, static_cast<int32_t>(std::round(orb_r * 0.74f)));
  const int32_t r_hot = std::max<int32_t>(1, static_cast<int32_t>(std::round(orb_r * 0.44f)));
  const int32_t r_white = std::max<int32_t>(1, static_cast<int32_t>(std::round(orb_r * 0.22f)));

  canvas.fillCircle(icx, icy, r_halo2, scaleRgb565(outer_tint, 0.24f * lum));
  canvas.fillCircle(icx, icy, r_halo1, scaleRgb565(lerpRgb(outer_tint, primary, 0.55f), 0.52f * lum));
  canvas.fillCircle(icx, icy, r_body, scaleRgb565(primary, 0.92f * lum));
  canvas.fillCircle(icx, icy, r_mid, blendRgb565(primary, core, 0.58f * lum));
  canvas.fillCircle(icx, icy, r_hot, scaleRgb565(core, lum));
  canvas.fillCircle(icx, icy, r_white, rgb565(255, 255, 255));

  if (state.expression == Expression::ReviewNeeded) {
    drawExclamationGlyph(canvas, cx, cy, orb_r * 1.05f, rgb565(42, 20, 4));
  } else if (r_body >= 8) {
    const int32_t sx = icx - std::max<int32_t>(2, r_body / 3);
    const int32_t sy = icy - std::max<int32_t>(2, r_body / 3);
    canvas.fillCircle(sx, sy, std::max<int32_t>(1, r_body / 5), rgb565(255, 255, 255));
  }
}

}  // namespace marvin::faces
