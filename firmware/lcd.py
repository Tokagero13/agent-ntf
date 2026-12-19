# ST7789 172x320 on the Waveshare ESP32-C6-LCD-1.47 (panel sits at column offset 34).
import framebuf
import struct
import time
from machine import SPI, Pin

W, H, XOFF = 172, 320, 34
R = 20  # corner radius of the visible panel area (rounded glass)


def rgb(r, g, b):
    # RGB565 byte-swapped: framebuf stores little-endian, the panel reads big-endian
    v = (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3
    return (v & 0xFF) << 8 | v >> 8


class LCD:
    def __init__(self):
        Pin(4, Pin.OUT, value=1)  # SD card CS high: it shares the SPI bus
        self.cs = Pin(14, Pin.OUT, value=1)
        self.dc = Pin(15, Pin.OUT, value=0)
        rst = Pin(21, Pin.OUT, value=1)
        self.bl = Pin(22, Pin.OUT, value=0)
        self.spi = SPI(1, baudrate=40_000_000, sck=Pin(7), mosi=Pin(6))
        self.buf = bytearray(W * H * 2)
        self.fb = framebuf.FrameBuffer(self.buf, W, H, framebuf.RGB565)
        rst(0)
        time.sleep_ms(20)
        rst(1)
        time.sleep_ms(120)
        self._cmd(0x11)  # sleep out
        time.sleep_ms(120)
        self._cmd(0x36, b"\x00")  # portrait
        self._cmd(0x3A, b"\x55")  # RGB565
        self._cmd(0x21)  # inversion on (IPS)
        self._cmd(0x13)
        self._cmd(0x29)  # display on
        self.fb.fill(0)
        self.show()
        self.bl(1)

    def _cmd(self, c, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([c]))
        if data:
            self.dc(1)
            self.spi.write(data)
        self.cs(1)

    def show(self):
        self._cmd(0x2A, struct.pack(">HH", XOFF, XOFF + W - 1))
        self._cmd(0x2B, struct.pack(">HH", 0, H - 1))
        self._cmd(0x2C, self.buf)

    def round_rect(self, x, y, w, h, r, color):
        fb = self.fb
        fb.hline(x + r, y, w - 2 * r, color)
        fb.hline(x + r, y + h - 1, w - 2 * r, color)
        fb.vline(x, y + r, h - 2 * r, color)
        fb.vline(x + w - 1, y + r, h - 2 * r, color)
        # framebuf quadrant mask: 1 top-right, 2 top-left, 4 bottom-left, 8 bottom-right
        fb.ellipse(x + w - 1 - r, y + r, r, r, color, False, 1)
        fb.ellipse(x + r, y + r, r, r, color, False, 2)
        fb.ellipse(x + r, y + h - 1 - r, r, r, color, False, 4)
        fb.ellipse(x + w - 1 - r, y + h - 1 - r, r, r, color, False, 8)

    def text_big(self, s, x, y, color, scale):
        t = framebuf.FrameBuffer(bytearray(len(s) * 8), len(s) * 8, 8, framebuf.MONO_HLSB)
        t.text(s, 0, 0, 1)
        for j in range(8):
            for i in range(len(s) * 8):
                if t.pixel(i, j):
                    self.fb.fill_rect(x + i * scale, y + j * scale, scale, scale, color)
