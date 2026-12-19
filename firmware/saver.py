# Screensaver shown when there are no sessions: Claude mascot scenes.
import math

import lcd

ORANGE = lcd.rgb(217, 119, 87)  # Claude orange
BLACK = lcd.rgb(0, 0, 0)
DIM = lcd.rgb(110, 60, 45)

# Clawd, from Claude Code's welcome banner: its half-block characters unpacked to pixels.
# A terminal cell is twice as tall as wide, so each pixel is drawn SX wide and 2*SX tall.
CLAWD = (
    "000111111111111000",
    "000110111111011000",  # eyes are the two holes
    "011111111111111110",  # arms
    "000111111111111000",
)
LEGS = ("000010100001010000", "000101000000101000")  # two walking frames
EYES = (5, 12)
SX = 5
SW, SH = 18 * SX, 5 * 2 * SX  # sprite size: 90 x 50


def clawd(fb, x, y, legs=0, eyes_closed=False, sx=SX, color=ORANGE):
    sy = 2 * sx
    for j, row in enumerate(CLAWD + (LEGS[legs],)):
        i = 0
        while i < 18:  # draw horizontal runs, not single pixels
            if row[i] == "1":
                k = i
                while k < 18 and row[k] == "1":
                    k += 1
                fb.fill_rect(x + i * sx, y + j * sy, (k - i) * sx, sy, color)
                i = k
            else:
                i += 1
    if eyes_closed:
        for e in EYES:
            fb.fill_rect(x + e * sx, y + sy, sx, sy, color)
            fb.fill_rect(x + e * sx - 1, y + sy + sy // 2, sx + 2, 2, BLACK)


def _tri(t, period):  # 0..1..0 triangle wave
    p = (t % period) / period
    return 2 * p if p < 0.5 else 2 - 2 * p


WHITE = lcd.rgb(255, 255, 255)


def glyph(fb, x, y, seed, color):
    # A made-up symbol: 5x7 pseudo-random bits, mirrored left-right so it reads like a letter.
    for j in range(7):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        bits = seed >> 16
        for i in range(3):
            if bits >> i & 1:
                fb.fill_rect(x + i * 2, y + j * 2, 2, 2, color)
                fb.fill_rect(x + (4 - i) * 2, y + j * 2, 2, 2, color)


def bubble(fb, x, y, seed):
    w, h = 62, 24
    fb.fill_rect(x + 2, y, w - 4, h, WHITE)  # rounded-ish body
    fb.fill_rect(x, y + 2, w, h - 4, WHITE)
    for k in range(6):  # tail down towards Clawd's head
        fb.hline(x + 14, y + h + k, 6 - k, WHITE)
    for n in range(5):
        glyph(fb, x + 4 + n * 11, y + 5, seed * 7 + n, BLACK)


def _rand(n):
    return (n * 1103515245 + 12345) & 0x7FFFFFFF


def speaking(t):
    # Random-looking but repeatable: per 6 s window, maybe one phrase at a random start, 1.5-3.5 s long.
    h = _rand(t // 6000)
    if (h >> 4) % 4 == 0:
        return False  # quiet window
    start, dur = h % 3000, 1500 + (h >> 8) % 2000
    return start <= t % 6000 < start + dur


def walk(fb, t):
    x = 8 + int(_tri(t, 8000) * (lcd.W - SW - 16))
    hop = t % 6000
    y = 130 - (int(math.sin(math.pi * hop / 600) * 30) if hop < 600 else 0)
    if speaking(t):
        bubble(fb, min(x + 10, lcd.W - 66), y - 34, t // 1500)
    clawd(fb, x, y, (t // 250) % 2, eyes_closed=(t % 3000) < 150)
    fb.hline(10, 130 + SH + 2, lcd.W - 20, DIM)


DVD_SX = 3  # smaller Clawd (54 x 30) so he has room to bounce
DVD_COLORS = (ORANGE, lcd.rgb(90, 170, 255), lcd.rgb(120, 230, 120), lcd.rgb(240, 200, 60),
              lcd.rgb(220, 110, 255), lcd.rgb(255, 255, 255))
PX, PY = 4000, 9000  # bounce periods (ms) across the width / height: ~60 px/s both ways; exact corner hit every 18 s


def dvd(fb, t):
    # Position as triangle waves = exact reflections off each edge; colour changes on every bounce.
    w, h = 18 * DVD_SX, 10 * DVD_SX
    x = 3 + int(_tri(t, PX) * (lcd.W - 6 - w))
    y = 3 + int(_tri(t, PY) * (lcd.H - 22 - 3 - h))  # inset for the rounded glass; clear of the IP footer
    bounces = t // (PX // 2) + t // (PY // 2)
    clawd(fb, x, y, (t // 200) % 2, (t % 3000) < 150, DVD_SX, DVD_COLORS[bounces % len(DVD_COLORS)])


def sleep(fb, t):
    x, y = (lcd.W - SW) // 2, 170
    clawd(fb, x, y + (1 if (t // 1500) % 2 else 0), 0, eyes_closed=True)  # slow breathing
    for k in range(3):
        p = ((t + k * 1000) % 3000) / 3000  # each z rises for 3 s
        zx = x + SW - 20 + int(p * 30)
        zy = y - 10 - int(p * 70)
        fb.text("Z" if k == 1 else "z", zx, zy, ORANGE if p < 0.6 else DIM)


SCENES = ((walk, 15000), (dvd, 45000), (sleep, 15000))  # (scene, duration ms)
CYCLE = sum(d for _, d in SCENES)


def draw(fb, t_ms):
    t = t_ms % CYCLE
    for scene, dur in SCENES:
        if t < dur:
            return scene(fb, t_ms)
        t -= dur
