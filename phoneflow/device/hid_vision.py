"""App-bound visual targets. Only the caller supplies the set of allowed meanings."""
from dataclasses import dataclass
import re
import struct
import unicodedata

from .android import LayoutUnavailable
from .commands import CommandTimeout
from .views import label


class Ambiguous(LayoutUnavailable):
    """Do not silently choose the first matching control or change the target."""


def _norm(value):
    return "".join(unicodedata.normalize("NFKC", value).split()).casefold()


@dataclass(frozen=True)
class Target:
    name: str
    labels: tuple[str, ...]
    region: tuple[float, float, float, float] = (0., 0., 1., 1.)
    classes: tuple[str, ...] = ()
    ids: tuple[str, ...] = ()
    ocr: bool = True

    def __post_init__(self):
        x, y, w, h = self.region
        if (not self.name or not (self.labels or self.classes or self.ids)
                or not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1)):
            raise ValueError("invalid visual target")


@dataclass(frozen=True)
class Hit:
    name: str
    x: int
    y: int
    source: str

    def summary(self):
        return {"target": self.name, "source": self.source, "point": [self.x, self.y]}


def _inside(display, region, x, y):
    left, top, w, h = region
    return (left*display.width <= x < (left+w)*display.width
            and top*display.height <= y < (top+h)*display.height)


def point_from_image(display, image, point, crop=None):
    """Map a point in a scaled screenshot/crop back to Android display pixels."""
    w, h = image
    x, y = point
    left, top, right, bottom = crop or (0, 0, display.width, display.height)
    if (not all(type(i) is int for i in (w,h,x,y,left,top,right,bottom))
            or not (0 <= x < w and 0 <= y < h and 0 <= left < right <= display.width
                    and 0 <= top < bottom <= display.height)):
        raise LayoutUnavailable
    return left + x*(right-left)//w, top + y*(bottom-top)//h


def _unique(target, points, source):
    found = set(points)
    if len(found) > 1:
        raise Ambiguous
    if not found:
        return None
    x, y = found.pop()
    return Hit(target.name, x, y, source)


def from_tree(tree, package, display, target):
    names = {_norm(s) for s in target.labels}
    points = []
    clickable = []
    blocked = False
    for node in tree.iter("node"):
        if node.get("package") != package:
            continue
        if target.classes and not node.get("class", "").endswith(target.classes):
            continue
        rid = node.get("resource-id", "").rsplit("/", 1)[-1]
        if (target.labels or target.ids) and rid not in target.ids and _norm(label(node)) not in names:
            continue
        # A real but unusable hit must not be reinterpreted by OCR.
        blocked = True
        if (node.get("enabled") == "false" or node.get("visible-to-user") == "false"
                or node.get("password") == "true"):
            continue
        rect = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if not rect:
            continue
        a,b,c,d = map(int, rect.groups())
        if not (a < c <= display.width and b < d <= display.height):
            continue
        x, y = (a+c)//2, (b+d)//2
        if _inside(display, target.region, x, y):
            # A nested icon may repeat the label with a slightly offset
            # center. Distinct buttons and unrelated siblings stay ambiguous.
            if node.get("clickable")=="false" and any(
                    l<=a<c<=r and t<=b<d<=bot and node in parent.iter("node")
                    for parent,l,t,r,bot in clickable):
                continue
            if node.get("clickable")=="true":
                clickable.append((node,a,b,c,d))
            points.append((x, y))
    if blocked and not points:
        raise LayoutUnavailable
    return _unique(target, points, "ui")


def from_ocr(rows, display, target, image):
    names = {_norm(s) for s in target.labels}
    hits = []
    for word, point in rows:
        if _norm(word) not in names:
            continue
        x, y = point_from_image(display, image, point)
        if _inside(display, target.region, x, y):
            hits.append((x, y))
    return _unique(target, hits, "ocr")


def locate(phone, package, display, target, *, tree=None, reader=None, resolve=None):
    """Exactly one required observation. Fall back only for missing UI data."""
    if tree is None:
        from .hid_control import DialogInterrupted
        try:
            tree = phone.layout()
        except DialogInterrupted:
            # The tree is available but covered. OCR may still see the
            # toolbar underneath and must not turn it into a fallback tap.
            raise
        except (LayoutUnavailable, CommandTimeout):
            tree = None
    if tree is not None:
        root = next(tree.iter("node"), None)
        if root is not None and root.get("package") not in (None, "", package):
            raise LayoutUnavailable
        found = resolve(tree,package,display) if resolve else None
        if found is None:found=from_tree(tree, package, display, target)
        if found:
            if target.name in ("search","feed","comments"):
                from .hid_clearance import safe_point
                x,y=safe_point(phone,tree,package,(found.x,found.y))
                return Hit(found.name,x,y,found.source)
            return found
    if not target.ocr or not target.labels or target.classes:
        raise LayoutUnavailable
    try:
        if reader is None:
            from .windows_ocr import locations as reader
        png = phone.capture(package)
        if (len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n")
                or png[12:16] != b"IHDR"):
            raise LayoutUnavailable
        size = struct.unpack(">II", png[16:24])
        if (min(size) < 1 or max(size) > 16384 or
                abs(size[0]*display.height-size[1]*display.width) > max(display.width, display.height)):
            raise LayoutUnavailable
        rows = reader(png, target.region, min(4, phone.control.remaining()))
    except (ImportError, TimeoutError, OSError, ValueError) as exc:
        raise LayoutUnavailable from exc
    found = from_ocr(rows, display, target, size)
    if not found:
        raise LayoutUnavailable
    if tree is not None and target.name in ("search","feed","comments"):
        from .hid_clearance import safe_point
        x,y=safe_point(phone,tree,package,(found.x,found.y))
        return Hit(found.name,x,y,found.source)
    return found
