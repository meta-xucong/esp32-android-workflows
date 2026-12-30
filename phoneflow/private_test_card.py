"""Synthetic, metadata-free PhoneFlow camera-roll fixture. No photos or I/O."""
import struct
import zlib


# White PF monogram surrounded by an asymmetric colour pattern. Each square
# supplies an independent interior probe after phone-side thumbnail scaling.
_GRID = (
    "2233344551",
    "2111111115",
    "2100010005",
    "2101010114",
    "3100010014",
    "3101110114",
    "3101110113",
    "4101110113",
    "4111111112",
    "1555443322",
)
_RGB = ((255, 255, 255), (19, 32, 70), (22, 199, 193),
        (255, 203, 57), (250, 84, 107), (130, 83, 240))


def fixture_png():
    def chunk(kind, data):
        size = struct.pack(">I", len(data))
        return size + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    header = struct.pack(">IIBBBBB", 800, 800, 8, 2, 0, 0, 0)
    raw = b"".join((b"\x00" + b"".join(bytes(_RGB[int(i)]) * 80 for i in row)) * 80 for row in _GRID)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def matches(pixels, box):
    """Only an unambiguous whole test pattern can be selected. Never use date or rank."""
    width, height, bgra = pixels
    l, t, r, b = box
    w, h = r-l, b-t
    if (not 0 <= l < r <= width or not 0 <= t < b <= height or
            min(w, h) < 64 or abs(w-h) > .07*w or len(bgra) != width*height*4):
        return False
    bad = 0
    for y, row in enumerate(_GRID):
        for x, c in enumerate(row):
            i = 4*((t+(2*y+1)*h//20)*width + l+(2*x+1)*w//20)
            if any(abs(a-v) > 48 for a, v in zip(bgra[i:i+3], reversed(_RGB[int(c)]))):
                bad += 1
                if bad > 8:
                    return False
    return True


def _detail(pixels, box, *, overlay):
    """Dense terminal match. Tolerate uniform dimming, never missing cells."""
    width, height, data = pixels
    l, t, r, b = box
    w, h = r-l, b-t
    if (not 0 <= l < r <= width or not 0 <= t < b <= height or
            min(w, h) < 64 or abs(w-h) > .07*w or len(data) != width*height*4):
        return False
    i = 4*((t+9*h//20)*width + l+7*w//20)
    white = sum(data[i:i+3]) / 3
    if not (138 if overlay else 205) <= white <= 255:
        return False
    for y, row in enumerate(_GRID):
        for x, c in enumerate(row):
            if overlay and x >= 7 and y < 3:
                # Douyin's top-right selection index obscures these probes.
                continue
            expected = [v*white/255 for v in reversed(_RGB[int(c)])]
            # XHS can obscure the outer edges. Sample the visible interior
            # of both border columns without rescaling the rest of the grid.
            xs = (8,) if not overlay and x == 0 else (2,) if not overlay and x == 9 else (2,5,8)
            failures = 0
            for dy in (1,3,5,7,9):
                for dx in xs:
                    i = 4*((t+(10*y+dy)*h//100)*width + l+(10*x+dx)*w//100)
                    if any(abs(a-v) > 35 for a, v in zip(data[i:i+3], expected)):
                        failures += 1
                        # The Cast pause handle overlaps the edge of the preview.
                        if overlay or x not in (0,9) or failures > 1:
                            return False
    return True


def selected(pixels, box):
    return _detail(pixels, box, overlay=True)


def preview(pixels, box):
    """The square photo is letterboxed within the preview image view."""
    l, t, r, b = box
    if not (0 <= l < r <= pixels[0] and 0 <= t < b <= pixels[1]):
        return False
    side = min(r-l, b-t)
    x, y = (l+r-side)//2, (t+b-side)//2
    return _detail(pixels, (x, y, x+side, y+side), overlay=False)
