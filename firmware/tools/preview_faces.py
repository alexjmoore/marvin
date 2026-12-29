#!/usr/bin/env python3
"""
Visual preview contact-sheet generator for Marvin animated face themes.

Mirrors the exact vibrant multi-color M5Canvas geometry, palettes, and expressions of:
  - CyberBot   ("cyber_bot")
  - Marvin     ("marvin")
  - PixelBuddy ("pixel_buddy")
  - OrbWave    ("orb_wave")
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Tuple

from PIL import Image, ImageDraw, ImageFont

Rgb = Tuple[float, float, float]
RgbInt = Tuple[int, int, int]

TILE_W = 320
TILE_H = 212


def clampf(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def lerpf(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgb(a: Rgb, b: Rgb, t: float) -> Rgb:
    t = clampf(t, 0.0, 1.0)
    return (lerpf(a[0], b[0], t), lerpf(a[1], b[1], t), lerpf(a[2], b[2], t))


def to_rgb(c: Rgb) -> RgbInt:
    return (
        int(clampf(round(c[0]), 0, 255)),
        int(clampf(round(c[1]), 0, 255)),
        int(clampf(round(c[2]), 0, 255)),
    )


def scale_rgb(c: Rgb, s: float) -> RgbInt:
    return to_rgb((c[0] * s, c[1] * s, c[2] * s))


def blend_rgb(a: Rgb, b: Rgb, t: float) -> RgbInt:
    return to_rgb(lerp_rgb(a, b, t))


def neon_spectrum(t: float) -> Rgb:
    u = t - math.floor(t)
    c_cyan = (0.0, 240.0, 255.0)
    c_mint = (48.0, 255.0, 196.0)
    c_gold = (255.0, 212.0, 52.0)
    c_mag = (255.0, 68.0, 186.0)
    if u < 0.333:
        return lerp_rgb(c_cyan, c_mint, u * 3.0)
    if u < 0.666:
        return lerp_rgb(c_mint, c_gold, (u - 0.333) * 3.0)
    return lerp_rgb(c_gold, c_mag, (u - 0.666) * 3.0)


class MockCanvas:
    """Faithful Pillow-backed equivalent of M5Canvas drawing primitives."""

    def __init__(self, width: int, height: int) -> None:
        self.w = width
        self.h = height
        self.img = Image.new("RGB", (width, height), (0, 0, 0))
        self.draw = ImageDraw.Draw(self.img)

    def width(self) -> int:
        return self.w

    def height(self) -> int:
        return self.h

    def fill_screen(self, color: RgbInt) -> None:
        self.draw.rectangle([0, 0, self.w - 1, self.h - 1], fill=color)

    def fill_rect(self, x: int, y: int, w: int, h: int, color: RgbInt) -> None:
        if w <= 0 or h <= 0:
            return
        self.draw.rectangle([x, y, x + w - 1, y + h - 1], fill=color)

    def fill_round_rect(
        self, x: int, y: int, w: int, h: int, r: int, color: RgbInt
    ) -> None:
        if w <= 0 or h <= 0:
            return
        r = max(0, min(r, w // 2, h // 2))
        self.draw.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius=r, fill=color)

    def draw_round_rect(
        self, x: int, y: int, w: int, h: int, r: int, color: RgbInt
    ) -> None:
        if w <= 0 or h <= 0:
            return
        r = max(0, min(r, w // 2, h // 2))
        self.draw.rounded_rectangle(
            [x, y, x + w - 1, y + h - 1], radius=r, outline=color
        )

    def fill_circle(self, cx: int, cy: int, r: int, color: RgbInt) -> None:
        if r <= 0:
            return
        self.draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)

    def draw_circle(self, cx: int, cy: int, r: int, color: RgbInt) -> None:
        if r <= 0:
            return
        self.draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color)

    def fill_triangle(
        self, x0: int, y0: int, x1: int, y1: int, x2: int, y2: int, color: RgbInt
    ) -> None:
        self.draw.polygon([(x0, y0), (x1, y1), (x2, y2)], fill=color)

    def draw_line(self, x0: int, y0: int, x1: int, y1: int, color: RgbInt) -> None:
        self.draw.line([(x0, y0), (x1, y1)], fill=color, width=1)

    def fill_arc(
        self,
        cx: int,
        cy: int,
        r_outer: int,
        r_inner: int,
        angle0: float,
        angle1: float,
        color: RgbInt,
    ) -> None:
        if r_outer < r_inner:
            r_outer, r_inner = r_inner, r_outer
        if r_outer <= 0 or angle1 <= angle0:
            return
        steps = max(12, int((angle1 - angle0) / 4.0))
        outer_pts, inner_pts = [], []
        for i in range(steps + 1):
            a = math.radians(lerpf(angle0, angle1, i / steps))
            ca, sa = math.cos(a), math.sin(a)
            outer_pts.append((cx + ca * r_outer, cy + sa * r_outer))
            inner_pts.append((cx + ca * r_inner, cy + sa * r_inner))
        self.draw.polygon(outer_pts + list(reversed(inner_pts)), fill=color)


def draw_thick_line(
    c: MockCanvas, x0: float, y0: float, x1: float, y1: float, thickness: float, color: RgbInt
) -> None:
    r = thickness * 0.5
    ir = int(round(r))
    if ir <= 0:
        c.draw_line(int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)), color)
        return
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length < 0.5:
        c.fill_circle(int(round(x0)), int(round(y0)), ir, color)
        return
    nx, ny = (-dy / length) * r, (dx / length) * r
    ax, ay = int(round(x0 + nx)), int(round(y0 + ny))
    bx, by = int(round(x0 - nx)), int(round(y0 - ny))
    cx_, cy_ = int(round(x1 + nx)), int(round(y1 + ny))
    ex, ey = int(round(x1 - nx)), int(round(y1 - ny))
    c.fill_triangle(ax, ay, bx, by, cx_, cy_, color)
    c.fill_triangle(bx, by, ex, ey, cx_, cy_, color)
    c.fill_circle(int(round(x0)), int(round(y0)), ir, color)
    c.fill_circle(int(round(x1)), int(round(y1)), ir, color)


def draw_radial_aura(
    c: MockCanvas, cx: float, cy: float, max_r: float, tint: Rgb, intensity: float = 1.0
) -> None:
    icx, icy = int(round(cx)), int(round(cy))
    for mult, scale in ((1.0, 0.08), (0.72, 0.14), (0.46, 0.21)):
        rr = int(round(max_r * mult))
        if rr >= 2:
            c.fill_circle(icx, icy, rr, scale_rgb(tint, scale * intensity))


def draw_sparkle4(
    c: MockCanvas, cx: float, cy: float, radius: float, color: RgbInt, core_color: RgbInt
) -> None:
    if radius < 1.5:
        return
    icx, icy = int(round(cx)), int(round(cy))
    ia = int(round(radius))
    iw = max(1, int(round(radius * 0.26)))
    c.fill_triangle(icx, icy - ia, icx - iw, icy, icx + iw, icy, color)
    c.fill_triangle(icx, icy + ia, icx - iw, icy, icx + iw, icy, color)
    c.fill_triangle(icx - ia, icy, icx, icy - iw, icx, icy + iw, color)
    c.fill_triangle(icx + ia, icy, icx, icy - iw, icx, icy + iw, color)
    c.fill_circle(icx, icy, iw, core_color)


def draw_exclamation_glyph(
    c: MockCanvas, cx: float, cy: float, height: float, color: RgbInt
) -> None:
    w = max(2.0, height * 0.22)
    bar_h = height * 0.56
    top_y = cy - height * 0.5
    c.fill_round_rect(
        int(round(cx - w * 0.5)),
        int(round(top_y)),
        int(round(w)),
        int(round(bar_h)),
        int(round(w * 0.45)),
        color,
    )
    dot_r = max(1, int(round(w * 0.55)))
    c.fill_circle(int(round(cx)), int(round(cy + height * 0.36)), dot_r, color)


# =============================================================================
# Theme 1: CyberBot ("cyber_bot")
# =============================================================================
def render_cyber_bot(
    c: MockCanvas, expr: str, t_sec: float = 1.35, audio: float = 0.72
) -> None:
    w, h = c.width(), c.height()
    compact = h < 110
    portrait = (not compact) and (h > w * 1.15)
    accents = {
        "happy": (44.0, 255.0, 206.0),
        "working": (46.0, 246.0, 192.0),
        "review_needed": (255.0, 186.0, 34.0),
        "sleepy": (128.0, 114.0, 232.0),
        "error": (255.0, 52.0, 84.0),
        "thinking": (76.0, 192.0, 255.0),
    }
    secs = {
        "happy": (255.0, 218.0, 64.0),
        "listening": (255.0, 64.0, 184.0),
        "speaking": (255.0, 92.0, 178.0),
        "thinking": (154.0, 82.0, 255.0),
        "working": (0.0, 210.0, 255.0),
        "review_needed": (255.0, 112.0, 26.0),
        "sleepy": (76.0, 168.0, 224.0),
        "error": (255.0, 138.0, 38.0),
    }
    accent = accents.get(expr, (0.0, 238.0, 255.0))
    sec = secs.get(expr, (28.0, 172.0, 255.0))
    dark_mask = (4, 6, 12)
    c.fill_screen(dark_mask)

    open_l, open_r, e_scale = 1.0, 1.0, 1.0
    gx, gy = 0.0, 0.0
    slant_l, slant_r, raise_r = 0.0, 0.0, 0.0
    if expr == "idle":
        gx, gy = 0.18, -0.05
    elif expr == "listening":
        open_l = open_r = 1.12
        e_scale = 1.06 + audio * 0.06
    elif expr == "thinking":
        open_l, open_r = 0.92, 0.98
        gx, gy, raise_r = 0.68, -0.35, 0.42
    elif expr == "working":
        open_l = open_r = 0.74
        slant_l = slant_r = 0.42
        gx, gy = 0.40, 0.12
    elif expr == "review_needed":
        open_l, open_r = 0.92, 1.12
        slant_l, raise_r = 0.25, 1.0
        gx, gy = 0.22, -0.18
    elif expr == "happy":
        open_l = open_r = 0.95
        gy = -0.15

    if not compact:
        if portrait:
            scale = min(w / 264.0, h / 212.0)
            eye_sep = 60.0 * scale
            mid_y = h * 0.48
            eye_cy = mid_y - 18.0 * scale
            mouth_cy = mid_y + 56.0 * scale
        else:
            scale = min(w / 320.0, h / 212.0)
            eye_sep = 66.0 * scale
            eye_cy = h * 0.43
            mouth_cy = h * 0.77
        eye_w = 62.0 * scale * e_scale
        eye_h = 74.0 * scale * e_scale
    else:
        scale = min(w / (180.0 if w >= h * 2 else 80.0), h / 64.0)
        eye_w = 22.0 * scale * e_scale
        eye_h = 26.0 * scale * e_scale
        eye_sep = 19.0 * scale
        eye_cy = h * 0.42
        mouth_cy = h * 0.80
    face_cx = w * 0.5

    if not compact:
        rim_r = max(8, int(round(16.0 * scale)))
        rim_rgb = lerp_rgb(accent, sec, 0.50)
        c.draw_round_rect(2, 2, w - 4, h - 4, rim_r, scale_rgb(rim_rgb, 0.24))
        c.draw_round_rect(3, 3, w - 6, h - 6, max(4, rim_r - 1), scale_rgb(accent, 0.42))

    max_gx = max(0.0, (w * 0.5) - (eye_sep + eye_w * 0.62 + 4.0))
    gx_px = clampf(gx * (4.0 if compact else 14.0) * scale, -max_gx, max_gx)
    gy_px = gy * (3.0 if compact else 10.0) * scale

    def draw_eye(cx: float, cy: float, op: float, sl: float, rz: float, is_r: bool) -> None:
        eff_h = max(3.0 if compact else 5.0, eye_h * clampf(op, 0.06, 1.25))
        ey = cy - rz * eye_h * 0.14
        if expr == "happy":
            r_out_f = max(5.0, eye_w * 0.48)
            thick = max(3.0 if compact else 6.0, eye_w * 0.22)
            r_in_f = max(2.0, r_out_f - thick)
            icx, icy = int(round(cx)), int(round(ey + eff_h * 0.14))
            ro, ri = int(round(r_out_f)), int(round(r_in_f))
            r_mid, cap_r = (ro + ri) // 2, max(2, (ro - ri) // 2)
            if not compact:
                c.fill_arc(icx, icy, ro + 4, max(1, ri - 4), 192.0, 348.0, scale_rgb(lerp_rgb(accent, sec, 0.35), 0.24))
                c.fill_arc(icx, icy, ro + 2, max(1, ri - 2), 194.0, 346.0, scale_rgb(accent, 0.45))
            c.fill_arc(icx, icy, ro, ri, 196.0, 344.0, to_rgb(accent))
            for deg in (196.0, 344.0):
                rad = math.radians(deg)
                c.fill_circle(icx + int(round(math.cos(rad) * r_mid)), icy + int(round(math.sin(rad) * r_mid)), cap_r, to_rgb(accent))
            hi_o = ro - max(1, cap_r // 2)
            hi_i = max(1, hi_o - max(1, cap_r // 2))
            c.fill_arc(icx, icy, hi_o, hi_i, 218.0, 292.0, (245, 255, 255))
            return
        r = min(eye_w, eff_h) * 0.38
        x0, y0 = int(round(cx - eye_w * 0.5)), int(round(ey - eff_h * 0.5))
        iw, ih, ir = max(4, int(round(eye_w))), max(3, int(round(eff_h))), max(1, int(round(r)))
        g_wide = max(2, int(round(eye_w * 0.13)))
        g_mid = max(1, int(round(eye_w * 0.065)))
        if not compact:
            c.fill_round_rect(x0 - g_wide, y0 - g_wide, iw + g_wide * 2, ih + g_wide * 2, ir + g_wide, scale_rgb(lerp_rgb(accent, sec, 0.35), 0.22))
            c.fill_round_rect(x0 - g_mid, y0 - g_mid, iw + g_mid * 2, ih + g_mid * 2, ir + g_mid, scale_rgb(accent, 0.44))
        else:
            c.fill_round_rect(x0 - g_mid, y0 - g_mid, iw + g_mid * 2, ih + g_mid * 2, ir + g_mid, scale_rgb(accent, 0.34))
        c.fill_round_rect(x0, y0, iw, ih, ir, to_rgb(accent))
        if ih >= (8 if compact else 16):
            px_, py_ = max(2, iw // 9), max(2, ih // 9)
            c.fill_round_rect(x0 + px_, y0 + py_, max(2, iw - px_ * 2), max(2, ih - py_ * 2), max(1, ir - px_ // 2), blend_rgb(accent, (245.0, 255.0, 255.0), 0.24))
            if not compact and ih >= 22:
                bw, bh = max(4, iw * 48 // 100), max(3, ih * 15 // 100)
                c.fill_round_rect(x0 + (iw - bw) // 2, y0 + ih - bh - max(3, ih // 12), bw, bh, bh // 2, blend_rgb(accent, lerp_rgb(sec, (255.0, 255.0, 255.0), 0.5), 0.55))
            sw, sh = max(3, int(round(eye_w * 0.26))), max(2, int(round(eff_h * 0.19)))
            c.fill_round_rect(x0 + int(round(eye_w * 0.17)), y0 + int(round(eff_h * 0.13)), sw, sh, max(1, sh // 2), (255, 255, 255))
            if not compact and ih >= 24:
                c.fill_circle(x0 + iw * 74 // 100, y0 + ih * 64 // 100, max(1, iw // 18), (255, 255, 255))
        if expr == "happy":
            c.fill_circle(int(round(cx)), int(round(ey + eff_h * 0.58)), int(round(eye_w * 0.56)), dark_mask)
            c.fill_rect(x0 - g_wide - 2, int(round(ey + eff_h * 0.28)), iw + g_wide * 2 + 4, int(round(eff_h)), dark_mask)
        if abs(sl) > 0.04:
            drop_in = max(0.0, sl) * eff_h * 0.44
            drop_out = max(0.0, -sl) * eff_h * 0.42
            ld, rd = (drop_in, drop_out) if is_r else (drop_out, drop_in)
            lx_, rx_, ty = x0 - g_wide - 2, x0 + iw + g_wide + 2, y0 - g_wide - 2
            ly, ry = y0 + int(round(ld)), y0 + int(round(rd))
            c.fill_triangle(lx_, ty, rx_, ty, lx_, ly, dark_mask)
            c.fill_triangle(rx_, ty, rx_, ry, lx_, ly, dark_mask)
        if is_r and rz > 0.25:
            lift = max(3.0, eye_h * 0.14) + rz * max(1.5, eye_h * 0.06)
            brow_y = ey - eff_h * 0.5 - lift
            tilt = max(1.0, eye_h * 0.045)
            draw_thick_line(c, cx - eye_w * 0.42, brow_y + tilt, cx + eye_w * 0.38, brow_y - tilt * 0.8, max(2.0, eye_w * 0.085), blend_rgb(accent, sec, 0.35))
        elif (not is_r) and expr == "review_needed":
            brow_y = ey - eff_h * 0.5 - max(2.0, eye_h * 0.09)
            draw_thick_line(c, cx - eye_w * 0.38, brow_y - eye_h * 0.02, cx + eye_w * 0.40, brow_y + eye_h * 0.06, max(2.0, eye_w * 0.08), to_rgb(sec))

    draw_eye(face_cx - eye_sep + gx_px, eye_cy + gy_px, open_l, slant_l, 0.0, False)
    draw_eye(face_cx + eye_sep + gx_px, eye_cy + gy_px, open_r, slant_r, raise_r, True)

    if not compact and expr in ("happy", "speaking", "listening"):
        pink = (255.0, 84.0, 168.0)
        blush_i = 0.90 if expr == "happy" else 0.55
        cw, ch = 20.0 * scale, 8.5 * scale
        cy_b = eye_cy + eye_h * (0.42 if expr == "happy" else 0.58)
        cx_l = max(cw * 0.6 + 6.0, face_cx - eye_sep - eye_w * 0.34 + gx_px * 0.4)
        cx_r = min(w - cw * 0.6 - 6.0, face_cx + eye_sep + eye_w * 0.34 + gx_px * 0.4)
        icw, ich = max(4, int(round(cw))), max(3, int(round(ch)))
        c.fill_round_rect(int(round(cx_l - cw * 0.5)), int(round(cy_b - ch * 0.5)), icw, ich, ich // 2, scale_rgb(pink, blush_i))
        c.fill_round_rect(int(round(cx_r - cw * 0.5)), int(round(cy_b - ch * 0.5)), icw, ich, ich // 2, scale_rgb(pink, blush_i))

    mcx = face_cx + gx_px * 0.25
    if expr == "listening":
        bars = 5 if compact else 7
        spacing = (6.5 if compact else 13.5) * scale
        bw = max(2.0, (3.5 if compact else 6.8) * scale)
        max_h = (14.0 if compact else 32.0) * scale
        base_h = (3.5 if compact else 6.5) * scale
        half = (bars - 1) * 0.5
        for i in range(bars):
            u = i / max(1.0, bars - 1)
            dist = abs(i - half) / max(1.0, half)
            env = 1.0 - dist * 0.52
            wave = 0.5 + 0.5 * math.sin(t_sec * 9.5 + i * 1.15)
            bh = clampf(base_h + (audio * (0.55 + 0.45 * wave) + 0.16 * wave) * env * max_h, base_h, max_h)
            bx = mcx + (i - half) * spacing
            ix, iy = int(round(bx - bw * 0.5)), int(round(mouth_cy - bh * 0.5))
            iw, ih = max(2, int(round(bw))), max(2, int(round(bh)))
            bar_rgb = lerp_rgb(accent, sec, 1.0 - dist * 0.85 + 0.12 * math.sin(t_sec * 3.0 + u * 4.0))
            if not compact:
                c.fill_round_rect(ix - 1, iy - 1, iw + 2, ih + 2, iw // 2 + 1, scale_rgb(bar_rgb, 0.34))
            c.fill_round_rect(ix, iy, iw, ih, iw // 2, to_rgb(bar_rgb))
            if not compact and ih >= 12:
                c.fill_round_rect(ix + 1, iy + 2, max(1, iw - 2), max(2, ih // 3), 1, blend_rgb(bar_rgb, (255.0, 255.0, 255.0), 0.65))
    elif expr == "thinking":
        spacing = (8.5 if compact else 20.0) * scale
        base_r = max(2.0, (2.5 if compact else 5.4) * scale)
        dot_cols = [(0.0, 238.0, 255.0), (176.0, 102.0, 255.0), (48.0, 255.0, 210.0)]
        for i in range(3):
            bounce = math.sin(t_sec * 4.2 - i * 0.9)
            dy = -max(0.0, bounce) * (3.5 if compact else 8.5) * scale
            bright = 0.58 + 0.42 * (0.5 + 0.5 * bounce)
            px, py = int(round(mcx + (i - 1.0) * spacing)), int(round(mouth_cy + dy))
            pr = max(1, int(round(base_r * (0.85 + 0.25 * bright))))
            if not compact:
                c.fill_circle(px, py, pr + 2, scale_rgb(dot_cols[i], 0.30 * bright))
            c.fill_circle(px, py, pr, scale_rgb(dot_cols[i], bright))
        if not compact:
            sr = 4.5 * scale
            ox = min(w - sr - 8.0, face_cx + eye_sep * 0.75 if portrait else face_cx + eye_sep + eye_w * 0.78)
            oy = max(sr + 8.0, eye_cy - eye_h * 1.15 if portrait else eye_cy - eye_h * 0.55)
            draw_sparkle4(c, ox, oy, sr, to_rgb(sec), (255, 255, 255))
    elif expr == "happy":
        ro = max(5, int(round((8.5 if compact else 24.0) * scale)))
        ri = max(2, ro - int(round((3.0 if compact else 6.0) * scale)))
        ay = int(round(mouth_cy - ro * 0.42))
        if not compact:
            c.fill_arc(int(round(mcx)), ay, ro + 2, max(1, ri - 2), 18.0, 162.0, scale_rgb(sec, 0.40))
        c.fill_arc(int(round(mcx)), ay, ro, ri, 20.0, 160.0, to_rgb(accent))
        if not compact and ri >= 6:
            c.fill_arc(int(round(mcx)), ay, ri - 1, max(1, ri - 5), 42.0, 138.0, (255, 112, 174))
            sr = 8.0 * scale
            sx_l = max(sr + 5.0, face_cx - eye_sep - eye_w * 0.78)
            sx_r = min(w - sr - 5.0, face_cx + eye_sep + eye_w * 0.78)
            sy = eye_cy - eye_h * 0.85 if portrait else eye_cy - eye_h * 0.42
            draw_sparkle4(c, sx_l, sy, sr, to_rgb(sec), (255, 255, 255))
            draw_sparkle4(c, sx_r, sy + 4.0 * scale, sr * 0.85, to_rgb(accent), (255, 255, 255))
    elif expr == "review_needed":
        mw = (12.0 if compact else 28.0) * scale
        draw_thick_line(c, mcx - mw * 0.5, mouth_cy + (1.0 if compact else 2.0) * scale, mcx + mw * 0.5, mouth_cy - (1.0 if compact else 3.0) * scale, max(2.0, (2.2 if compact else 4.5) * scale), blend_rgb(accent, sec, 0.25))
        amber = (255.0, 192.0, 38.0)
        br = (8.0 if compact else 15.0) * scale
        bx = min(w - br - 3.0, face_cx + eye_sep + eye_w * 1.05) if compact else (min(w - br - 6.0, face_cx + eye_sep * 0.85) if portrait else w - 29.0 * scale)
        by = h * 0.30 if compact else (max(br + 8.0, eye_cy - eye_h * 1.55) if portrait else 32.0 * scale)
        c.fill_circle(int(round(bx)), int(round(by)), int(round(br * 1.32)), scale_rgb(sec, 0.28))
        c.fill_circle(int(round(bx)), int(round(by)), int(round(br)), scale_rgb(amber, 0.25))
        c.draw_circle(int(round(bx)), int(round(by)), int(round(br)), to_rgb(amber))
        draw_exclamation_glyph(c, bx, by, br * 1.15, (255, 232, 128))
    else:
        ro = max(5, int(round((7.0 if compact else 19.0) * scale)))
        ri = max(2, ro - int(round((2.2 if compact else 4.5) * scale)))
        ay = int(round(mouth_cy - ro * 0.55))
        if not compact:
            c.fill_arc(int(round(mcx)), ay, ro + 1, max(1, ri - 1), 32.0, 148.0, scale_rgb(accent, 0.35))
        c.fill_arc(int(round(mcx)), ay, ro, ri, 35.0, 145.0, blend_rgb(accent, (255.0, 255.0, 255.0), 0.20))
        if not compact:
            mr = max(1, int(round(2.2 * scale)))
            c.fill_circle(int(max(10.0, face_cx - eye_sep - eye_w * 0.82)), int(max(10.0, eye_cy - eye_h * 0.52)), mr, scale_rgb(accent, 0.55))
            c.fill_circle(int(min(w - 10.0, face_cx + eye_sep + eye_w * 0.82)), int(min(h - 10.0, mouth_cy)), mr, scale_rgb(sec, 0.45))


# =============================================================================
# Theme 2: Marvin ("marvin")
# =============================================================================
def render_marvin(
    c: MockCanvas, expr: str, t_sec: float = 1.35, audio: float = 0.72
) -> None:
    w, h = c.width(), c.height()
    compact = h < 110
    portrait = (not compact) and (h > w * 1.15)
    accents = {
        "review_needed": (255.0, 182.0, 36.0),
        "error": (255.0, 54.0, 72.0),
        "happy": (56.0, 255.0, 206.0),
        "sleepy": (68.0, 146.0, 198.0),
        "working": (32.0, 244.0, 224.0),
        "thinking": (64.0, 218.0, 255.0),
    }
    secs = {
        "review_needed": (255.0, 114.0, 24.0),
        "error": (255.0, 136.0, 34.0),
        "happy": (255.0, 224.0, 72.0),
        "listening": (255.0, 72.0, 190.0),
        "speaking": (0.0, 220.0, 255.0),
        "thinking": (148.0, 92.0, 255.0),
        "working": (120.0, 255.0, 140.0),
    }
    accent = accents.get(expr, (24.0, 252.0, 184.0))
    sec = secs.get(expr, (0.0, 198.0, 255.0))
    c.fill_screen((5, 8, 14))

    cx, cy = w * 0.5, h * 0.5
    if not compact:
        draw_radial_aura(c, cx, cy, min(w, h) * 0.47, lerp_rgb(accent, sec, 0.45), 0.95)

    scale = min(w / 80.0, h / 64.0) if compact else (min(w / 280.0, h / 212.0) if portrait else min(w / 320.0, h / 212.0))
    slate_body, slate_inner, slate_rim = (24, 34, 48), (36, 50, 68), (82, 108, 136)
    visor_recess, visor_edge = (7, 12, 20), (56, 82, 108)

    if compact:
        vw, vh = min(w - 6.0, h * 3.2), h * 0.84
        vx, vy = int(round(cx - vw * 0.5)), int(round(cy - vh * 0.5))
        ivw, ivh = int(round(vw)), int(round(vh))
        vr = max(4, ivh // 4)
        c.fill_round_rect(vx, vy, ivw, ivh, vr, slate_body)
        c.draw_round_rect(vx, vy, ivw, ivh, vr, slate_rim)
        c.fill_round_rect(vx + 3, vy + 3, ivw - 6, ivh - 6, max(2, vr - 2), visor_recess)
    else:
        hw, hh = 248.0 * scale, (204.0 if portrait else 176.0) * scale
        hx, hy = int(round(cx - hw * 0.5)), int(round(cy - hh * 0.5))
        ihw, ihh, hr = int(round(hw)), int(round(hh)), int(round(42.0 * scale))
        c.fill_round_rect(hx, hy, ihw, ihh, hr, slate_body)
        c.draw_round_rect(hx, hy, ihw, ihh, hr, slate_rim)
        c.draw_round_rect(hx + 1, hy + 1, ihw - 2, ihh - 2, hr - 1, slate_inner)
        sw = int(round(hw * 0.56))
        c.draw_line(int(round(cx - sw * 0.5)), hy + 2, int(round(cx + sw * 0.5)), hy + 2, (172, 206, 236))
        c.draw_line(int(round(cx - sw * 0.42)), hy + 3, int(round(cx + sw * 0.42)), hy + 3, (92, 120, 148))
        # Glowing mood-colored ear-pod LEDs!
        pod_y = int(round(cy - 6.0 * scale))
        pod_w, pod_h = max(4, int(round(7.0 * scale))), max(16, int(round(40.0 * scale)))
        pod_led = to_rgb(lerp_rgb(accent, sec, 0.35))
        lx, rx = max(1, hx - pod_w + 2), min(w - pod_w - 1, hx + ihw - 2)
        for px_ in (lx, rx):
            c.fill_round_rect(px_, pod_y - pod_h // 2, pod_w, pod_h, 2, (56, 74, 96))
            c.fill_round_rect(px_ + 1, pod_y - pod_h // 3, max(2, pod_w - 2), pod_h * 2 // 3, 1, pod_led)

        vw, vh = 206.0 * scale, 78.0 * scale
        vx, vy = int(round(cx - vw * 0.5)), int(round(cy - 14.0 * scale - vh * 0.5))
        ivw, ivh, vr = int(round(vw)), int(round(vh)), int(round(18.0 * scale))
        c.fill_round_rect(vx, vy, ivw, ivh, vr, visor_recess)
        for sy in range(vy + 6, vy + ivh - 5, 5):
            c.draw_line(vx + vr // 2, sy, vx + ivw - vr // 2, sy, (12, 22, 34))
        sh_len = max(8, int(round(22.0 * scale)))
        c.draw_line(vx + vr // 2 + 4, vy + 5, vx + vr // 2 + 4 - sh_len // 3, vy + 5 + sh_len, (28, 46, 66))
        c.draw_line(vx + vr // 2 + 10, vy + 5, vx + vr // 2 + 10 - sh_len // 3, vy + 5 + sh_len, (28, 46, 66))
        c.draw_round_rect(vx, vy, ivw, ivh, vr, visor_edge)
        c.fill_triangle(int(round(cx - 10 * scale)), vy + ivh + 1, int(round(cx + 10 * scale)), vy + ivh + 1, int(round(cx)), vy + ivh - int(round(12 * scale)), slate_body)

    lid_l, lid_r, gx, gy = 0.36, 0.36, 0.0, 0.08
    if expr == "listening":
        lid_l = lid_r = 0.08
    elif expr == "thinking":
        lid_l, lid_r, gx = 0.44, 0.20, 0.55
    elif expr == "review_needed":
        lid_l, lid_r, gx = 0.46, 0.05, 0.45
    elif expr == "happy":
        lid_l = lid_r = 0.16
        gy = -0.15

    compact_slit = compact and (w >= h * 2)
    eye_cy = cy - ((5.5 if compact_slit else 3.0) if compact else 14.0) * scale
    eye_sep = (18.0 if compact else 49.0) * scale
    eye_w = (22.0 if compact else 60.0) * scale
    eye_h = (15.0 if compact else 42.0) * scale
    gx_px = gx * (2.5 if compact else 9.0) * scale
    gy_px = gy * (1.5 if compact else 5.0) * scale

    if expr in ("working", "thinking"):
        span = eye_sep * 1.7 if compact else 90.0 * scale
        scan_x = cx + math.sin(t_sec * 2.2) * span
        trail = -(3.0 if compact else 8.0) * scale
        sy0, sy1 = int(round(eye_cy - eye_h * 0.60)), int(round(eye_cy + eye_h * 0.60))
        c.draw_line(int(round(scan_x + trail)), sy0 + 3, int(round(scan_x + trail)), sy1 - 3, scale_rgb(sec, 0.35))
        c.draw_line(int(round(scan_x + trail * 0.45)), sy0 + 1, int(round(scan_x + trail * 0.45)), sy1 - 1, scale_rgb(sec, 0.65))
        c.draw_line(int(round(scan_x)), sy0, int(round(scan_x)), sy1, blend_rgb(accent, (255.0, 255.0, 255.0), 0.65))

    def draw_tri(ecx: float, ecy: float, lid: float, is_r: bool) -> None:
        d = 1.0 if is_r else -1.0
        top_y, bot_y = ecy - eye_h * 0.44, ecy + eye_h * 0.52
        in_x, out_x, ap_x = ecx - d * eye_w * 0.46, ecx + d * eye_w * 0.52, ecx - d * eye_w * 0.06
        out_ty = top_y + (-eye_h * 0.08 if expr == "happy" else eye_h * 0.14)
        p2, p1 = max(3.0, eye_w * 0.15), max(2.0, eye_w * 0.075)
        for p, s in ((p2, 0.18), (p1, 0.40)):
            c.fill_triangle(int(round(in_x - d * p)), int(round(top_y - p)), int(round(out_x + d * p)), int(round(out_ty - p * 0.5)), int(round(ap_x)), int(round(bot_y + p)), scale_rgb(accent, s))
        c.fill_triangle(int(round(in_x)), int(round(top_y)), int(round(out_x)), int(round(out_ty)), int(round(ap_x)), int(round(bot_y)), to_rgb(accent))
        icx, icy = (in_x + out_x + ap_x) / 3.0, (top_y + out_ty + bot_y) / 3.0
        c.fill_triangle(int(round(lerpf(icx, in_x, 0.62))), int(round(lerpf(icy, top_y, 0.62))), int(round(lerpf(icx, out_x, 0.62))), int(round(lerpf(icy, out_ty, 0.62))), int(round(lerpf(icx, ap_x, 0.55))), int(round(lerpf(icy, bot_y, 0.55))), blend_rgb(accent, (240.0, 255.0, 252.0), 0.52))
        c.fill_triangle(int(round(lerpf(icx, in_x, 0.30))), int(round(lerpf(icy, top_y, 0.30))), int(round(lerpf(icx, out_x, 0.30))), int(round(lerpf(icy, out_ty, 0.30))), int(round(lerpf(icx, ap_x, 0.25))), int(round(lerpf(icy, bot_y, 0.25))), blend_rgb(accent, (255.0, 255.0, 255.0), 0.85))
        if lid > 0.03:
            lb = lerpf(top_y - 2.0, bot_y - 1.5, clampf(lid, 0.0, 0.96))
            lx_, rx_ = int(round(min(in_x, out_x) - p2 - 2)), int(round(max(in_x, out_x) + p2 + 2))
            ty, by = int(round(top_y - p2 - 3)), int(round(lb))
            if by > ty:
                c.fill_rect(lx_, ty, rx_ - lx_, by - ty, visor_recess)
                fr = clampf((lb - top_y) / max(1.0, bot_y - top_y), 0.0, 1.0)
                el, er = int(round(min(lerpf(in_x, ap_x, fr), lerpf(out_x, ap_x, fr)))), int(round(max(lerpf(in_x, ap_x, fr), lerpf(out_x, ap_x, fr))))
                if er > el + 2:
                    c.draw_line(el, by, er, by, blend_rgb(accent, (255.0, 255.0, 255.0), 0.35))

    draw_tri(cx - eye_sep + gx_px, eye_cy + gy_px, lid_l, False)
    draw_tri(cx + eye_sep + gx_px, eye_cy + gy_px, lid_r, True)

    if not compact:
        sw, sh = 124.0 * scale, 16.0 * scale
        scy = cy + (60.0 if portrait else 54.0) * scale
        sx, sy = int(round(cx - sw * 0.5)), int(round(scy - sh * 0.5))
        isw, ish = int(round(sw)), int(round(sh))
        c.fill_round_rect(sx, sy, isw, ish, max(2, ish // 2), (6, 10, 18))
        c.draw_round_rect(sx, sy, isw, ish, max(2, ish // 2), (62, 84, 108))
        if expr in ("speaking", "listening"):
            bars = 13
            step = (sw - 14.0) / bars
            bw, half = max(2.0, step * 0.62), (bars - 1) * 0.5
            for i in range(bars):
                dist = abs(i - half) / max(1.0, half)
                wave = 0.5 + 0.5 * math.sin(t_sec * 9.0 + i * 0.85)
                energy = audio * (0.6 + 0.4 * wave) + 0.14 * wave
                bh = clampf(2.0 + energy * (1.0 - dist * 0.55) * (sh - 3.5), 2.0, sh - 3.0)
                bx = cx + (i - half) * step
                bar_rgb = lerp_rgb(accent, (255.0, 232.0, 96.0), 0.55 * energy) if dist < 0.35 else lerp_rgb(accent, sec, dist * 0.85)
                c.fill_round_rect(int(round(bx - bw * 0.5)), int(round(scy - bh * 0.5)), int(round(bw)), int(round(bh)), 1, to_rgb(bar_rgb))
        elif expr in ("working", "thinking"):
            seg_w = sw * 0.26
            gx_s = sx + 4.0 + 0.68 * (sw - seg_w - 8.0)
            c.fill_round_rect(int(round(gx_s - 2)), sy + 2, int(round(seg_w + 4)), max(2, ish - 4), 1, scale_rgb(sec, 0.55))
            c.fill_round_rect(int(round(gx_s)), sy + 2, int(round(seg_w)), max(2, ish - 4), 1, to_rgb(accent))
        elif expr == "review_needed":
            pw = sw * 0.60
            c.fill_round_rect(int(round(cx - pw * 0.5)), sy + 2, int(round(pw)), max(2, ish - 4), 1, blend_rgb(sec, accent, 0.65))
        else:
            pw = sw * 0.40
            c.fill_round_rect(int(round(cx - pw * 0.5)), int(round(scy - 1.5)), int(round(pw)), 3, 1, scale_rgb(accent, 0.65))

    if expr == "review_needed":
        amber = (255.0, 192.0, 38.0)
        br = (6.5 if compact else 14.0) * scale
        bx = min(w - br - 6.0, cx + eye_sep + eye_w * 0.95) if compact else min(w - br - 4.0, cx + 102.0 * scale)
        by = cy - 3.0 * scale if compact else cy - (74.0 if portrait else 62.0) * scale
        c.fill_circle(int(round(bx)), int(round(by)), int(round(br * 1.30)), scale_rgb(sec, 0.30))
        c.draw_circle(int(round(bx)), int(round(by)), int(round(br)), to_rgb(amber))
        draw_exclamation_glyph(c, bx, by, br * 1.25, (255, 236, 140))
    elif expr == "happy" and not compact:
        sr = 7.0 * scale
        draw_sparkle4(c, min(w - sr - 5.0, cx + 100.0 * scale), max(sr + 5.0, cy - (72.0 if portrait else 60.0) * scale), sr, to_rgb(sec), (255, 255, 255))


# =============================================================================
# Theme 3: PixelBuddy ("pixel_buddy")
# =============================================================================
def render_pixel_buddy(
    c: MockCanvas, expr: str, t_sec: float = 1.35, audio: float = 0.72
) -> None:
    w, h = c.width(), c.height()
    compact = h < 110
    portrait = (not compact) and (h > w * 1.15)
    accents = {
        "happy": (68.0, 255.0, 214.0),
        "review_needed": (88.0, 240.0, 255.0),
        "sleepy": (136.0, 142.0, 242.0),
        "error": (255.0, 64.0, 92.0),
        "working": (64.0, 248.0, 188.0),
        "thinking": (88.0, 224.0, 255.0),
    }
    accent = accents.get(expr, (56.0, 242.0, 255.0))
    bg = (11, 7, 30)
    main_c = to_rgb(accent)
    shadow_c = scale_rgb(accent, 0.42)
    shine = (255, 255, 255)
    blush, blush_soft = (255, 92, 168), (184, 54, 126)
    amber, amber_hi, amber_dark = (255, 206, 48), (255, 244, 168), (168, 102, 16)
    violet, mint, magenta, coral = (172, 96, 255), (52, 255, 198), (255, 72, 192), (255, 112, 74)
    frame = {"review_needed": amber_dark, "error": (146, 32, 54), "happy": (42, 138, 124), "listening": (126, 42, 128)}.get(expr, (62, 54, 138))

    c.fill_screen(bg)
    px = max(2, min(w // 26, h // 17) if compact else (min(w // 28, h // 26) if portrait else min(w // 36, h // 21)))
    ox, oy = w // 2, h // 2 + (0 if compact else px)

    def px_rect(gx: int, gy: int, gw: int, gh: int, col: RgbInt) -> None:
        c.fill_rect(ox + gx * px, oy + gy * px, gw * px, gh * px, col)

    if not compact:
        fw = (w // px) // 2 - 2
        fh_t, fh_b = (oy // px) - 2, ((h - oy) // px) - 2
        px_rect(-fw, -fh_t, 3, 1, frame); px_rect(-fw, -fh_t, 1, 3, frame)
        px_rect(fw - 3, -fh_t, 3, 1, frame); px_rect(fw - 1, -fh_t, 1, 3, frame)
        px_rect(-fw, fh_b - 1, 3, 1, frame); px_rect(-fw, fh_b - 3, 1, 3, frame)
        px_rect(fw - 3, fh_b - 1, 3, 1, frame); px_rect(fw - 1, fh_b - 3, 1, 3, frame)
        if fw >= 14:
            px_rect(-fw + 2, -fh_t + 4, 1, 1, shine)
            px_rect(fw - 3, fh_b - 5, 1, 1, amber)
            if fh_t >= 11:
                px_rect(-fw + 3, fh_b - 4, 1, 1, magenta)

    gx_off = (0 if compact else 1) if expr == "review_needed" else (1 if expr == "thinking" else 0)
    gy_off = -1 if expr == "thinking" else 0

    def draw_eye(ex: int, ey: int, ew: int, eh: int, wide: bool = False) -> None:
        px_rect(ex, ey, ew, eh, main_c)
        px_rect(ex, ey + eh - 1, ew, 1, shadow_c)
        px_rect(ex + 1, ey + 1, 1, 1, shine)
        if ew >= 4 and eh >= 4:
            px_rect(ex + ew - 2, ey + eh - 2, 1, 1, shine if wide else mint)

    if expr == "happy":
        for ex in (-10, 4):
            px_rect(ex, -2, 1, 2, main_c); px_rect(ex + 1, -3, 1, 1, main_c)
            px_rect(ex + 2, -4, 2, 1, shine); px_rect(ex + 4, -3, 1, 1, main_c); px_rect(ex + 5, -2, 1, 2, main_c)
        px_rect(-12, 1, 3, 1, blush); px_rect(-11, 1, 1, 1, shine)
        px_rect(9, 1, 3, 1, blush); px_rect(10, 1, 1, 1, shine)
        if not compact:
            sy = -12 if portrait else -8
            sx_l, sx_r = (-11, 10) if portrait else (-15, 14)
            px_rect(sx_l, sy, 1, 3, amber); px_rect(sx_l - 1, sy + 1, 3, 1, amber); px_rect(sx_l, sy + 1, 1, 1, shine)
            px_rect(sx_r, sy + 1, 1, 3, mint); px_rect(sx_r - 1, sy + 2, 3, 1, mint); px_rect(sx_r, sy + 2, 1, 1, shine)
    elif expr == "listening":
        draw_eye(-10, -6, 5, 5, True); draw_eye(5, -6, 5, 5, True)
        px_rect(-9, -8, 3, 1, mint); px_rect(6, -8, 3, 1, mint)
        px_rect(-12, 0, 2, 1, blush); px_rect(10, 0, 2, 1, blush)
    elif expr == "review_needed":
        draw_eye(-10 + gx_off, -5, 4, 4, False); draw_eye(4 + gx_off, -6, 5, 5, True)
        px_rect(-10 + gx_off, -7, 4, 1, shadow_c)
        px_rect(4 + gx_off, -8, 4, 1, amber); px_rect(8 + gx_off, -7, 1, 1, amber_hi)
    elif expr == "thinking":
        draw_eye(-9 + gx_off, -5 + gy_off, 5, 5, False); draw_eye(5 + gx_off, -5 + gy_off, 5, 5, False)
        px_rect(-9 + gx_off, -7 + gy_off, 4, 1, violet); px_rect(6 + gx_off, -8 + gy_off, 4, 1, violet)
    else:
        draw_eye(-9, -5, 5, 5, False); draw_eye(5, -5, 5, 5, False)
        px_rect(-11, 0, 2, 1, blush_soft); px_rect(9, 0, 2, 1, blush_soft)

    if expr == "listening":
        cols = [main_c, mint, amber, coral, magenta]
        for i in range(5):
            wave = 0.5 + 0.5 * math.sin(t_sec * 10.0 + i * 1.3)
            bh = max(1, min(4, int(round((audio * (0.6 + 0.4 * wave) + 0.18 * wave) * (1.0 - abs(i - 2.0) * 0.22) * 4.4))))
            px_rect(-7 + i * 3, 5 - bh, 2, bh, cols[i])
            if bh >= 3:
                px_rect(-7 + i * 3, 5 - bh, 2, 1, shine)
    elif expr == "thinking":
        px_rect(-2, 3, 4, 1, main_c)
        dot_x = 3 if portrait else 10
        dot_y = -6 if compact else (-12 if portrait else -8)
        dcols = [main_c, violet, magenta]
        for i in range(3):
            px_rect(dot_x + i * 3, dot_y + (-1 if i == 1 else 0), 2, 2, shine if i == 1 else dcols[i])
    elif expr == "review_needed":
        px_rect(-2, 3, 3, 1, main_c)
        bx = 6 if portrait else 12
        by = -6 if compact else (-17 if portrait else -10)
        px_rect(bx, by, 5, 7, amber); px_rect(bx - 1, by + 1, 7, 5, amber); px_rect(bx, by, 3, 1, amber_hi)
        px_rect(bx + 2, by + 1, 1, 3, bg); px_rect(bx + 2, by + 5, 1, 1, bg)
        if not compact:
            px_rect(bx - 2, by, 1, 1, shine)
    elif expr == "happy":
        px_rect(-4, 2, 1, 1, main_c); px_rect(-3, 3, 6, 1, main_c); px_rect(3, 2, 1, 1, main_c); px_rect(-2, 4, 4, 1, blush)
    else:
        px_rect(-3, 3, 1, 1, main_c); px_rect(-2, 4, 4, 1, mint); px_rect(2, 3, 1, 1, main_c)


# =============================================================================
# Theme 4: OrbWave ("orb_wave")
# =============================================================================
def render_orb_wave(
    c: MockCanvas, expr: str, t_sec: float = 1.35, audio: float = 0.72
) -> None:
    w, h = c.width(), c.height()
    compact = h < 110
    portrait = (not compact) and (h > w * 1.15)
    palettes = {
        "review_needed": ((255.0, 186.0, 32.0), (255.0, 248.0, 198.0), (255.0, 92.0, 24.0)),
        "happy": ((44.0, 255.0, 194.0), (246.0, 255.0, 232.0), (255.0, 214.0, 52.0)),
        "listening": ((24.0, 232.0, 255.0), (236.0, 252.0, 255.0), (255.0, 62.0, 188.0)),
        "thinking": ((42.0, 218.0, 255.0), (234.0, 248.0, 255.0), (164.0, 76.0, 255.0)),
    }
    primary, core, outer = palettes.get(expr, ((24.0, 224.0, 255.0), (228.0, 252.0, 255.0), (98.0, 72.0, 248.0)))

    c.fill_screen((4, 5, 14))
    cx, cy = w * 0.5, h * 0.5
    icx, icy = int(round(cx)), int(round(cy))
    base_r = min(w, h) * (0.22 if compact else (0.205 if portrait else 0.19))
    c_scale = 1.14 if expr == "listening" else (0.90 if expr == "thinking" else 1.02)
    orb_r = base_r * c_scale
    max_ring_r = min(w, h) * 0.465
    spin = (t_sec * 124.0) % 360.0

    draw_radial_aura(c, cx, cy, max_ring_r, outer, 1.05)

    if not compact:
        for m in range(4):
            a = t_sec * (0.28 + 0.08 * m) + m * 1.57
            rx, ry = min(w * 0.44, max_ring_r * 1.25), min(h * 0.43, max_ring_r * 1.25)
            c.fill_circle(int(round(cx + math.cos(a) * rx)), int(round(cy + math.sin(a) * ry)), 2 if m % 2 == 0 else 1, to_rgb(primary if m % 2 == 0 else outer))

    if expr == "listening":
        for i in range(3):
            phase = (0.18 + i * 0.333) % 1.0
            rr = min(max_ring_r, orb_r * (1.22 + phase * (0.88 + audio * 0.32)))
            c.draw_circle(icx, icy, int(round(rr)), scale_rgb(primary if i % 2 == 0 else outer, (1.0 - phase) * (0.45 + 0.55 * audio)))
        if not compact:
            r_in = orb_r * 1.42
            for i in range(16):
                u = i / 16.0
                a = u * math.tau + t_sec * 0.65
                wave = 0.5 + 0.5 * math.sin(t_sec * 11.0 + i * 1.4)
                ln = min(max_ring_r - r_in, base_r * (0.14 + (audio * 0.42 + 0.08) * wave))
                if ln > 1.0:
                    draw_thick_line(c, cx + math.cos(a) * r_in, cy + math.sin(a) * r_in, cx + math.cos(a) * (r_in + ln), cy + math.sin(a) * (r_in + ln), max(1.6, base_r * 0.06), scale_rgb(neon_spectrum(u + t_sec * 0.15), 0.60 + 0.40 * wave))
    elif expr == "thinking":
        r1o = int(round(min(max_ring_r * 0.80, orb_r * 1.48)))
        r1i = max(1, r1o - (2 if compact else 4))
        r2o = int(round(min(max_ring_r - 2.0, orb_r * 1.88)))
        r2i = max(1, r2o - (2 if compact else 4))
        c.draw_circle(icx, icy, r1o - 1, scale_rgb(primary, 0.18))
        c.draw_circle(icx, icy, r2o - 1, scale_rgb(outer, 0.20))
        c.fill_arc(icx, icy, r1o, r1i, spin, spin + 100.0, to_rgb(primary))
        c.fill_arc(icx, icy, r1o, r1i, spin + 180.0, spin + 255.0, scale_rgb(primary, 0.55))
        rev = 360.0 - ((spin * 0.78) % 360.0)
        c.fill_arc(icx, icy, r2o, r2i, rev, rev + 88.0, to_rgb(outer))
        c.fill_arc(icx, icy, r2o, r2i, rev + 180.0, rev + 245.0, scale_rgb(outer, 0.55))
        rad1, rad2 = math.radians(spin + 100.0), math.radians(rev)
        c.fill_circle(int(round(cx + math.cos(rad1) * r1o)), int(round(cy + math.sin(rad1) * r1o)), 2 if compact else 4, (255, 255, 255))
        c.fill_circle(int(round(cx + math.cos(rad2) * r2o)), int(round(cy + math.sin(rad2) * r2o)), 2 if compact else 3, blend_rgb(outer, (255.0, 255.0, 255.0), 0.70))
    elif expr == "review_needed":
        for i in range(2):
            phase = (0.22 + i * 0.50) % 1.0
            rr = min(max_ring_r, orb_r * (1.22 + phase * 1.15))
            c.draw_circle(icx, icy, int(round(rr)), scale_rgb(lerp_rgb(primary, outer, phase), (1.0 - phase) * 0.90))
        br = int(round(min(max_ring_r * 0.88, orb_r * 1.56)))
        bri = max(1, br - (2 if compact else 5))
        c.fill_arc(icx, icy, br, bri, 325.0, 395.0, to_rgb(primary))
        c.fill_arc(icx, icy, br, bri, 145.0, 215.0, to_rgb(primary))
    elif expr == "happy":
        r1, r2 = min(max_ring_r * 0.80, orb_r * 1.48), min(max_ring_r - 4.0, orb_r * 1.88)
        c.draw_circle(icx, icy, int(round(r1)), scale_rgb(primary, 0.78))
        c.draw_circle(icx, icy, int(round(r2)), scale_rgb(outer, 0.65))
        for i in range(4):
            a = math.radians(spin) + i * (math.pi * 0.5)
            draw_sparkle4(c, cx + math.cos(a) * r2, cy + math.sin(a) * r2, max(2.5, base_r * 0.16), to_rgb(outer if i % 2 == 0 else primary), (255, 255, 255))
    else:
        r1, r2 = min(max_ring_r * 0.78, orb_r * 1.50), min(max_ring_r - 2.0, orb_r * 1.90)
        c.draw_circle(icx, icy, int(round(r1)), scale_rgb(primary, 0.62))
        c.draw_circle(icx, icy, int(round(r2)), scale_rgb(outer, 0.45))
        c.fill_circle(int(round(cx + math.cos(0.6) * r1)), int(round(cy + math.sin(0.6) * r1)), 2 if compact else 3, (255, 255, 255))
        c.fill_circle(int(round(cx + math.cos(2.4) * r2)), int(round(cy + math.sin(2.4) * r2)), 1 if compact else 3, to_rgb(outer))

    c.fill_circle(icx, icy, int(round(min(max_ring_r, orb_r * 1.42))), scale_rgb(outer, 0.24))
    c.fill_circle(icx, icy, int(round(min(max_ring_r, orb_r * 1.18))), scale_rgb(lerp_rgb(outer, primary, 0.55), 0.52))
    c.fill_circle(icx, icy, int(round(orb_r)), scale_rgb(primary, 0.92))
    c.fill_circle(icx, icy, int(round(orb_r * 0.74)), blend_rgb(primary, core, 0.58))
    c.fill_circle(icx, icy, int(round(orb_r * 0.44)), to_rgb(core))
    c.fill_circle(icx, icy, max(1, int(round(orb_r * 0.22))), (255, 255, 255))
    if expr == "review_needed":
        draw_exclamation_glyph(c, cx, cy, orb_r * 1.05, (42, 20, 4))
    else:
        rb = int(round(orb_r))
        c.fill_circle(icx - max(2, rb // 3), icy - max(2, rb // 3), max(1, rb // 5), (255, 255, 255))


THEMES = [
    ("CyberBot (cyber_bot)", render_cyber_bot),
    ("Marvin (marvin)", render_marvin),
    ("PixelBuddy (pixel_buddy)", render_pixel_buddy),
    ("OrbWave (orb_wave)", render_orb_wave),
]

DEFAULT_EXPRESSIONS = [
    ("Idle", "idle"),
    ("Listening", "listening"),
    ("Thinking", "thinking"),
    ("Happy", "happy"),
    ("ReviewNeeded", "review_needed"),
]


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def build_contact_sheet(output_path: Path, tile_size: Tuple[int, int]) -> Path:
    tile_w, tile_h = tile_size
    pad, header_h, row_label_w, col_header_h = 14, 46, 232, 30
    total_w = row_label_w + len(DEFAULT_EXPRESSIONS) * (tile_w + pad) + pad
    total_h = header_h + col_header_h + len(THEMES) * (tile_h + pad) + pad

    sheet = Image.new("RGB", (total_w, total_h), (12, 14, 22))
    draw = ImageDraw.Draw(sheet)
    title_font, label_font = load_font(20), load_font(15)
    draw.text((pad, 12), f"Marvin Vibrant Face Themes - Contact Sheet ({tile_w}x{tile_h})", fill=(232, 240, 250), font=title_font)

    for col_idx, (col_label, _) in enumerate(DEFAULT_EXPRESSIONS):
        tx = row_label_w + col_idx * (tile_w + pad) + tile_w // 2
        bbox = draw.textbbox((0, 0), col_label, font=label_font)
        draw.text((tx - (bbox[2] - bbox[0]) // 2, header_h + 6), col_label, fill=(148, 196, 230), font=label_font)

    for row_idx, (theme_label, renderer) in enumerate(THEMES):
        ty = header_h + col_header_h + row_idx * (tile_h + pad)
        draw.text((pad, ty + tile_h // 2 - 9), theme_label, fill=(220, 230, 242), font=label_font)
        for col_idx, (_, expr_key) in enumerate(DEFAULT_EXPRESSIONS):
            tx = row_label_w + col_idx * (tile_w + pad)
            canvas = MockCanvas(tile_w, tile_h)
            renderer(canvas, expr_key, t_sec=1.35, audio=0.72)
            sheet.paste(canvas.img, (tx, ty))
            draw.rectangle([tx - 1, ty - 1, tx + tile_w, ty + tile_h], outline=(52, 62, 82), width=1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path)
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Marvin vibrant face theme preview contact sheet.")
    parser.add_argument("-o", "--output", type=Path, default=Path("faces_preview.png"))
    parser.add_argument("--portrait", action="store_true", help="M5StickS3 portrait (135x216)")
    parser.add_argument("--stick-landscape", action="store_true", help="M5StickS3 landscape (240x113)")
    parser.add_argument("--compact", action="store_true", help="Compact header (160x64)")
    parser.add_argument("--tile", type=str, default=None, help="Custom WxH tile size")
    args = parser.parse_args()
    if args.tile:
        tw_s, th_s = args.tile.lower().split("x")
        tile_size = (int(tw_s), int(th_s))
    elif args.portrait:
        tile_size = (135, 216)
    elif args.stick_landscape:
        tile_size = (240, 113)
    elif args.compact:
        tile_size = (160, 64)
    else:
        tile_size = (TILE_W, TILE_H)
    out = build_contact_sheet(args.output, tile_size=tile_size)
    print(f"Wrote vibrant face preview contact sheet to {out.resolve()}")


if __name__ == "__main__":
    main()
