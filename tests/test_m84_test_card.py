import unittest
from tools.private_test_card import matches, fixture_png, _GRID, _RGB


class Product(unittest.TestCase):
    def test_generated_fixture(self):
        import zlib
        data=fixture_png()
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertNotIn(b"eXIf",data)
        start=data.index(b'IDAT')+4
        pixels=zlib.decompress(data[start:])
        self.assertEqual(len(pixels),800*2401)
        bgra=b''.join(bytes((b,g,r,255)) for y in range(800) for r,g,b in
                      zip(*[iter(pixels[2401*y+1:2401*(y+1)])]*3))
        self.assertTrue(matches((800,800,bgra),(0,0,800,800)))


def thumbnail(unit):
    wh=10*unit
    return wh,wh,b"".join(b"".join(bytes((*reversed(_RGB[int(c)]),255))*unit for c in row)*unit for row in _GRID)


class Compatibility(unittest.TestCase):
    def test_resolutions(self):
        for unit in (7,15,32,48):
            px=thumbnail(unit)
            self.assertTrue(matches(px,(0,0,*px[:2])))


class Counterexamples(unittest.TestCase):
    def test_unrelated_tiles_invalid_bounds(self):
        px=thumbnail(12)
        for box in ((0,0,80,80),(-1,0,120,120),(0,0,121,120),(0,0,30,30)):
            self.assertFalse(matches(px,box))
        self.assertFalse(matches((120,120,bytes(120*120*4)),(0,0,120,120)))
        self.assertFalse(matches((120,120,px[2][::-1]),(0,0,120,120)))
