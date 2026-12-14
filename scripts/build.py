#!/usr/bin/env python3
"""Draws every image on the profile README.

Each image is plain SVG written by this file: the assembly line is projected
from 3D boxes and animated with CSS, and all text is converted to outlines so
it looks the same on every machine. Run it with:

    python3 scripts/build.py            # fetch fresh numbers, then draw
    python3 scripts/build.py --offline  # draw from scripts/data.json only

Numbers (stars, followers, subscribers, video views) are cached in
scripts/data.json, so a failed fetch never breaks the page.
"""
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "scripts" / "fonts"
OUT = ROOT / "assets"
DATA = ROOT / "scripts" / "data.json"

THEMES = {
    "light": dict(bg="#F6F2E9", edge="#E4DDCC", ink="#1C1B18", mute="#7B7567", hair="#D2CAB7",
                  f1="#FDFBF6", f2="#F0EADC", f3="#E2DAC7", acc="#E2562B", acc2="#F3C4AE"),
    "dark": dict(bg="#11151A", edge="#272D36", ink="#EDE8DC", mute="#8F8A7E", hair="#3A414B",
                 f1="#202730", f2="#181D24", f3="#12161B", acc="#FF7B4A", acc2="#6B3320"),
}


# ───────────────────────────── text as outlines ─────────────────────────────

class Face:
    def __init__(self, key, filename):
        self.key = key
        self.tt = TTFont(FONTS / filename)
        self.glyphs = self.tt.getGlyphSet()
        self.cmap = self.tt.getBestCmap()
        self.upm = self.tt["head"].unitsPerEm
        self.adv = {g: m[0] for g, m in self.tt["hmtx"].metrics.items()}
        self.pairs, self.classes = {}, []
        self._load_kerning()

    def _load_kerning(self):
        if "GPOS" not in self.tt:
            return
        gpos = self.tt["GPOS"].table
        wanted = set()
        for rec in gpos.FeatureList.FeatureRecord:
            if rec.FeatureTag == "kern":
                wanted.update(rec.Feature.LookupListIndex)
        for index in sorted(wanted):
            lookup = gpos.LookupList.Lookup[index]
            for sub in lookup.SubTable:
                if lookup.LookupType == 9:
                    sub = sub.ExtSubTable
                if type(sub).__name__ != "PairPos":
                    continue
                if sub.Format == 1:
                    for i, first in enumerate(sub.Coverage.glyphs):
                        for rec in sub.PairSet[i].PairValueRecord:
                            value = getattr(rec.Value1, "XAdvance", 0) or 0 if rec.Value1 else 0
                            self.pairs.setdefault((first, rec.SecondGlyph), value)
                else:
                    self.classes.append((set(sub.Coverage.glyphs), sub))

    def kern(self, a, b):
        if (a, b) in self.pairs:
            return self.pairs[(a, b)]
        for coverage, sub in self.classes:
            if a in coverage:
                c1 = sub.ClassDef1.classDefs.get(a, 0)
                c2 = sub.ClassDef2.classDefs.get(b, 0)
                value = sub.Class1Record[c1].Class2Record[c2].Value1
                return (getattr(value, "XAdvance", 0) or 0) if value else 0
        return 0

    def layout(self, s, track=0.0):
        """Returns [(glyph name, x)], total width; both in font units."""
        x, out, prev = 0.0, [], None
        for ch in s:
            g = self.cmap.get(ord(ch))
            if g is None:
                raise KeyError(f"{self.key} has no glyph for {ch!r}")
            if prev:
                x += self.kern(prev, g)
            out.append((g, x))
            x += self.adv[g] + track * self.upm
            prev = g
        return out, x - (track * self.upm if s else 0)

    def outline(self, g):
        pen = SVGPathPen(self.glyphs)
        self.glyphs[g].draw(pen)
        return pen.getCommands()


FACES = {}


def face(key):
    if not FACES:
        FACES.update(
            serif=Face("serif", "InstrumentSerif-Regular.ttf"),
            italic=Face("italic", "InstrumentSerif-Italic.ttf"),
            mono=Face("mono", "JetBrainsMono-Regular.ttf"),
            monom=Face("monom", "JetBrainsMono-Medium.ttf"),
        )
    return FACES[key]


def n(v):
    """Short number for SVG attributes."""
    return f"{v:.2f}".rstrip("0").rstrip(".")


class Doc:
    def __init__(self, w, h, theme, title):
        self.w, self.h, self.theme, self.title = w, h, theme, title
        self.c = THEMES[theme]
        self.defs, self.body, self.css = {}, [], []

    def add(self, *parts):
        self.body.extend(parts)

    def _glyph(self, f, g):
        key = (f.key, g)
        if key not in self.defs:
            self.defs[key] = (f"g{len(self.defs)}", f.outline(g))
        return self.defs[key][0]

    def measure(self, s, size, font="mono", track=0.0):
        f = face(font)
        return f.layout(s, track)[1] * size / f.upm

    def T(self, s, x, y, size, font="mono", cls="ink", anchor="start", track=0.0):
        """Text as outlines. Returns the SVG; `y` is the baseline."""
        f = face(font)
        glyphs, width = f.layout(s, track)
        k = size / f.upm
        if anchor == "end":
            x -= width * k
        elif anchor == "middle":
            x -= width * k / 2
        uses = "".join(
            f'<use href="#{self._glyph(f, g)}" x="{n(gx)}"/>' for g, gx in glyphs if f.outline(g)
        )
        return (f'<g class="{cls}" transform="translate({n(x)} {n(y)}) '
                f'scale({k:.5f} {-k:.5f})">{uses}</g>')

    def t(self, *a, **kw):
        self.add(self.T(*a, **kw))

    def panel(self, r=22):
        self.add(f'<rect class="panel" x="0.75" y="0.75" width="{self.w - 1.5}" '
                 f'height="{self.h - 1.5}" rx="{r}"/>')

    def render(self):
        c = self.c
        css = f"""
*{{vector-effect:non-scaling-stroke}}
.panel{{fill:{c['bg']};stroke:{c['edge']};stroke-width:1.5}}
.ink{{fill:{c['ink']}}}.mute{{fill:{c['mute']}}}.acc{{fill:{c['acc']}}}
.s,.sm,.h,.sa{{fill:none;stroke-linecap:round;stroke-linejoin:round}}
.s{{stroke:{c['ink']};stroke-width:1.3}}
.sm{{stroke:{c['mute']};stroke-width:1}}
.h{{stroke:{c['hair']};stroke-width:1}}
.sa{{stroke:{c['acc']};stroke-width:1.6}}
.f1,.f2,.f3,.fa,.fb,.fg{{stroke:{c['ink']};stroke-width:1.3;stroke-linejoin:round}}
.f1{{fill:{c['f1']}}}.f2{{fill:{c['f2']}}}.f3{{fill:{c['f3']}}}
.fa{{fill:{c['acc']}}}.fb{{fill:{c['acc2']}}}.fg{{fill:{c['f1']};fill-opacity:.35}}
.d{{fill:{c['ink']}}}.da{{fill:{c['acc']}}}.dm{{fill:{c['mute']}}}.dh{{fill:{c['hair']}}}
""" + "\n".join(self.css)
        defs = "".join(f'<path id="{gid}" d="{d}"/>' for gid, d in self.defs.values())
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
                f'width="{self.w}" height="{self.h}" role="img" aria-label="{self.title}">'
                f"<title>{self.title}</title><style>{css}</style><defs>{defs}</defs>"
                + "".join(self.body) + "</svg>\n")


# ───────────────────────────── projection ─────────────────────────────

class Axo:
    """A fixed three-quarter view. x runs right and a little up, y runs toward
    the viewer, z runs up. The viewer sees the top (+z), the front (+y) and
    the left end (-x) of every box."""

    def __init__(self, turn=-20, tilt=40):
        a, e = math.radians(turn), math.radians(tilt)
        self.ex = (math.cos(a), math.sin(a) * math.sin(e))
        self.ey = (-math.sin(a), math.cos(a) * math.sin(e))
        self.ez = (0.0, -math.cos(e))
        self.lo, self.hi = [math.inf, math.inf], [-math.inf, -math.inf]

    def v(self, dx=0.0, dy=0.0, dz=0.0):
        """A step in the world, as a step on screen."""
        return (dx * self.ex[0] + dy * self.ey[0] + dz * self.ez[0],
                dx * self.ex[1] + dy * self.ey[1] + dz * self.ez[1])

    def p(self, x, y, z):
        px, py = self.v(x, y, z)
        self.lo = [min(self.lo[0], px), min(self.lo[1], py)]
        self.hi = [max(self.hi[0], px), max(self.hi[1], py)]
        return (px, py)

    def pts(self, points):
        return " ".join(f"{a:.1f},{b:.1f}" for a, b in (self.p(*q) for q in points))

    def poly(self, points, cls):
        return f'<polygon class="{cls}" points="{self.pts(points)}"/>'

    def line(self, points, cls="s", extra=""):
        return f'<polyline class="{cls}" points="{self.pts(points)}" {extra}/>'

    def box(self, x, y, z, w, d, h, cls=("f1", "f2", "f3")):
        top = [(x, y, z + h), (x + w, y, z + h), (x + w, y + d, z + h), (x, y + d, z + h)]
        front = [(x, y + d, z + h), (x + w, y + d, z + h), (x + w, y + d, z), (x, y + d, z)]
        end = [(x, y, z + h), (x, y + d, z + h), (x, y + d, z), (x, y, z)]
        return self.poly(top, cls[0]) + self.poly(front, cls[1]) + self.poly(end, cls[2])

    def tub(self, x, y, z, w, d, h, wall, cls=("f1", "f2", "f3")):
        """An open-top box. Returns (inside, outside): draw its contents between the two."""
        xi, yi, xj, yj = x + wall, y + wall, x + w - wall, y + d - wall
        zt, zf = z + h, z + min(wall * 0.6, h)
        inside = (self.poly([(xi, yi, zt), (xj, yi, zt), (xj, yi, zf), (xi, yi, zf)], cls[2])
                  + self.poly([(xj, yi, zt), (xj, yj, zt), (xj, yj, zf), (xj, yi, zf)], cls[1])
                  + self.poly([(xi, yi, zf), (xj, yi, zf), (xj, yj, zf), (xi, yj, zf)], cls[1]))
        outer = self.pts([(x, y, zt), (x + w, y, zt), (x + w, y + d, zt), (x, y + d, zt)])
        inner = self.pts([(xi, yi, zt), (xj, yi, zt), (xj, yj, zt), (xi, yj, zt)])
        ring = (f'<path class="{cls[0]}" fill-rule="evenodd" d="M{" L".join(outer.split())}Z '
                f'M{" L".join(inner.split())}Z"/>')
        outside = (ring + self.poly([(x, y + d, zt), (x + w, y + d, zt), (x + w, y + d, z), (x, y + d, z)], cls[1])
                   + self.poly([(x, y, zt), (x, y + d, zt), (x, y + d, z), (x, y, z)], cls[2]))
        return inside, outside

    # Flat drawing surfaces: u runs right, v runs down, origin at the top-left.
    def _face(self, origin, u, w, content):
        e, f = self.p(*origin)
        return (f'<g transform="matrix({u[0]:.4f} {u[1]:.4f} {w[0]:.4f} {w[1]:.4f} {e:.2f} {f:.2f})">'
                f"{content}</g>")

    def fy(self, x, y, ztop, content):
        """The front of a box: u along x, v down."""
        return self._face((x, y, ztop), self.ex, (-self.ez[0], -self.ez[1]), content)

    def fz(self, x, y, z, content):
        """The top of a box: u along x, v toward the viewer."""
        return self._face((x, y, z), self.ex, self.ey, content)


def R(u, v, w, h, cls, rx=0):
    return f'<rect class="{cls}" x="{n(u)}" y="{n(v)}" width="{n(w)}" height="{n(h)}" rx="{n(rx)}"/>'


def O(u, v, r, cls):
    return f'<circle class="{cls}" cx="{n(u)}" cy="{n(v)}" r="{n(r)}"/>'


def L(points, cls="s", extra=""):
    return f'<polyline class="{cls}" points="{" ".join(f"{n(a)},{n(b)}" for a, b in points)}" {extra}/>'


def star(cx, cy, r, cls="acc"):
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.42
        pts.append(f"{cx + rr * math.cos(a):.2f},{cy + rr * math.sin(a):.2f}")
    return f'<polygon class="{cls}" points="{" ".join(pts)}"/>'


def gear(teeth, r, holes):
    """A spur gear around the origin, with pitch radius r."""
    m, step = 2 * r / teeth, 2 * math.pi / teeth
    pts = []
    for i in range(teeth):
        for da, rr in ((-0.29, r - m * 0.75), (-0.17, r + m * 0.65), (0.17, r + m * 0.65), (0.29, r - m * 0.75)):
            a = (i + da) * step
            pts.append(f"{rr * math.cos(a):.2f},{rr * math.sin(a):.2f}")
    ring = "".join(O(r * 0.5 * math.cos(i * 2 * math.pi / holes), r * 0.5 * math.sin(i * 2 * math.pi / holes),
                     r * 0.14, "f2") for i in range(holes))
    return f'<polygon class="f1" points="{" ".join(pts)}"/>' + ring + O(0, 0, r * 0.2, "f3") + O(0, 0, 1.4, "d")


def fmt(v):
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if v >= 100_000:
        return f"{v / 1000:.0f}K"
    if v >= 10_000:
        s = f"{v / 1000:.1f}".rstrip("0").rstrip(".")
        return s + "K"
    return f"{v:,}"


# ───────────────────────────── the machine ─────────────────────────────

STAGES = ["DESIGN", "PRINT", "ASSEMBLE", "TEST", "FILM", "SHARE"]
PITCH = 172        # distance between stations, in world units
PERIOD = 6         # seconds per step of the line
MOVE = 70          # the belt stands still until this percent of each period
EASE = (0.65, 0, 0.35, 1)
FLOOR = -88        # the belt's top is at z = 0


def ease_time(progress):
    """The fraction of a move at which the EASE curve has covered `progress` of the distance."""
    x1, y1, x2, y2 = EASE
    for i in range(4001):
        s = i / 4000
        y = 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s ** 3
        if y >= progress:
            return 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s ** 3
    return 1.0


def machine(d):
    """A six-station line. Every PERIOD seconds each station does its job and
    the belt moves everything one station on, so one period loops forever:
    what leaves a station is drawn exactly like what the next one starts with.
    Returns the drawing, its projection, and where each station's label goes."""
    ax = Axo()
    D = PITCH
    bez = "cubic-bezier(%s,%s,%s,%s)" % tuple(n(v) for v in EASE)
    back, base, items, tools, front = [], [], [], [], []

    def kf(name, frames, ease="linear", rest=""):
        """A looping animation as a class. `rest` is the style without motion."""
        body = "".join(f"{n(p)}%{{{props}}}" for p, props in frames)
        d.css.append(f"@keyframes {name}{{{body}}}.{name}{{{rest}animation:{name} {PERIOD}s {ease} infinite}}")

    def tr(dx=0.0, dy=0.0, dz=0.0):
        return "transform:translate({:.3f}px,{:.3f}px)".format(*ax.v(dx, dy, dz))

    def show(name, on, off=None, fade=1.5, rest=""):
        """Hidden, then visible from `on` to `off` percent (or to the end)."""
        frames = [(0, "opacity:0"), (on, "opacity:0"), (on + fade, "opacity:1")]
        if off is None:
            frames.append((100, "opacity:1"))
        else:
            frames += [(off, "opacity:1"), (off + fade * 2, "opacity:0"), (100, "opacity:0")]
        kf(name, frames, rest=rest)

    def g(cls, *parts):
        return f'<g class="{cls}">{"".join(parts)}</g>'

    kf("adv", [(0, tr()), (MOVE, tr()), (100, tr(D))], bez)

    # ── the belt ──
    x0, x1 = -1.45 * D, 4.72 * D
    base.append(ax.poly([(x0, -52, FLOOR), (x1, -52, FLOOR), (x1, 52, FLOOR), (x0, 52, FLOOR)], "shade"))
    legs = [-1.2 * D] + [(i + 0.5) * D for i in range(5)]
    for x in legs:
        base.append(ax.box(x - 4, 43, FLOOR, 8, 8, -12 - FLOOR, ("f1", "f1", "f3")))
    base.append(ax.line([(legs[0], 51, FLOOR + 16), (legs[-1], 51, FLOOR + 16)], "h"))
    base.append(ax.box(x0, -52, -12, x1 - x0, 104, 12, ("f2", "f2", "f3")))
    top = ax.pts([(x0, -52, 0), (x1, -52, 0), (x1, 52, 0), (x0, 52, 0)])
    bounds = ax.lo, ax.hi
    ticks = "".join(ax.line([(x0 + j * D / 5, -52, 0), (x0 + j * D / 5, 52, 0)], "h") for j in range(-5, 31))
    ax.lo, ax.hi = bounds  # the ticks run past both ends of the belt and are clipped
    base.append(f'<clipPath id="belt"><polygon points="{top}"/></clipPath>'
                f'<g clip-path="url(#belt)">{g("adv", ticks)}</g>')
    base.append(ax.line([(x0, -44, 0), (x1, -44, 0)], "h") + ax.line([(x0, 44, 0), (x1, 44, 0)], "h"))
    # Two teeth per step, so both gears end each step looking as they started.
    kf("ga", [(0, "transform:rotate(0deg)"), (MOVE, "transform:rotate(0deg)"), (100, "transform:rotate(72deg)")], bez)
    kf("gb", [(0, "transform:rotate(30deg)"), (MOVE, "transform:rotate(30deg)"), (100, "transform:rotate(-90deg)")], bez)
    base.append(ax.fy(x0 + 56, 53, -12, R(-4, -1, 100, 73, "f2", 8)
                      + f'<g transform="translate(29 36)">{g("ga", gear(10, 25, 5))}</g>'
                      + f'<g transform="translate(69 36)">{g("gb", gear(6, 15, 3))}</g>'))

    # ── the thing being made ──
    def plate(cx):
        return ax.box(cx - 60, -42, 0, 120, 84, 4, ("f1", "f2", "f3"))

    def shell(cx, h=16.0):
        return ax.tub(cx - 50, -33, 4, 100, 66, h, 5)

    def board(cx, z=8.0):
        out = ax.box(cx - 43, -26, z, 86, 52, 2, ("fb", "fb", "fb"))
        return out + ax.fz(cx - 43, -26, z + 2, R(8, 7, 24, 17, "f1", 1) + R(42, 9, 14, 14, "d", 1.5)
                           + R(64, 7, 15, 9, "f1", 1) + L([(10, 36), (30, 36), (37, 43), (72, 43)], "s")
                           + "".join(O(46 + i * 7, 33, 1.3, "d") for i in range(4)))

    def cover(cx, z=20.0):
        return (ax.box(cx - 50, -33, z, 100, 66, 6)
                + ax.fz(cx - 50, -33, z + 6, R(7, 7, 86, 52, "f2", 4) + R(11, 11, 78, 44, "f1", 2)))

    def on_screen(cx, content):
        return ax.fz(cx - 50, -33, 26, f'<g transform="translate(11 11)">{content}</g>')

    # What the screen shows once it works: a greeting, a reading, a status dot.
    lit = [d.T("HELLO", 9, 20, 12.5, "monom", "ink", track=0.1),
           L([(9, 34), (20, 34), (26, 27), (33, 37), (40, 25), (47, 32), (58, 32)], "sa"),
           O(67, 14.5, 3.4, "da")]
    hello = "".join(lit)

    def corner(cx, sx, sy, up):
        return (cx + 50 * sx, 33 * sy, 26 if up else 4)

    loop = [(-1, 1), (1, 1), (1, -1), (-1, -1)]

    def edges(cx):
        """The twelve edges of the design, in the order they get drawn."""
        out = [(corner(cx, *loop[i], 0), corner(cx, *loop[(i + 1) % 4], 0)) for i in range(4)]
        out += [(corner(cx, *c, 0), corner(cx, *c, 1)) for c in loop]
        return out + [(corner(cx, *loop[i], 1), corner(cx, *loop[(i + 1) % 4], 1)) for i in range(4)]

    def edge(a, b, cls=""):
        (px, py), (qx, qy) = ax.p(*a), ax.p(*b)
        return (f'<g transform="translate({px:.1f} {py:.1f})">'
                f'<line class="wf {cls}" x2="{qx - px:.1f}" y2="{qy - py:.1f}"/></g>')

    def closed(cx, lit):
        inside, outside = shell(cx)
        return plate(cx) + inside + outside + cover(cx) + (on_screen(cx, hello) if lit else "")

    # ── 01 design: a cursor draws the part, then it gets dimensioned ──
    cx = 0
    times = [3, 8, 13, 18, 24, 24, 24, 24, 29, 34, 39, 44]
    wire = ""
    for i, (a, b) in enumerate(edges(cx)):
        kf(f"e{i}", [(0, "transform:scale(0)"), (times[i], "transform:scale(0)"),
                     (times[i] + (4 if 4 <= i < 8 else 5), "transform:scale(1)"), (100, "transform:scale(1)")])
        wire += edge(a, b, f"e{i}")
    kf("fin", [(0, "opacity:0"), (25, "opacity:1"), (100, "opacity:1")])
    slot_in = g("adv", g("fin", plate(-D)))
    slot_design = g("adv", plate(cx) + wire)

    stops = [(3, corner(cx, -1, 1, 0)), (8, corner(cx, 1, 1, 0)), (13, corner(cx, 1, -1, 0)),
             (18, corner(cx, -1, -1, 0)), (23, corner(cx, -1, 1, 0)), (28, corner(cx, -1, 1, 1)),
             (29, corner(cx, -1, 1, 1)), (34, corner(cx, 1, 1, 1)), (39, corner(cx, 1, -1, 1)),
             (44, corner(cx, -1, -1, 1)), (49, corner(cx, -1, 1, 1))]
    at = lambda q, dx=0, dy=0: "transform:translate({:.1f}px,{:.1f}px)".format(ax.p(*q)[0] + dx, ax.p(*q)[1] + dy)
    frames = [(0, at(stops[0][1]) + ";opacity:0")] + [(t, at(q) + ";opacity:1") for t, q in stops]
    frames += [(54, at(stops[-1][1], -16, 12) + ";opacity:1"), (58, at(stops[-1][1], -16, 12) + ";opacity:0"),
               (100, at(stops[0][1]) + ";opacity:0")]
    kf("cur", frames, rest="opacity:0;")
    tools.append('<polygon class="cur" points="0,0 0,15.5 4.2,11.8 7.2,18 9.8,16.8 6.9,10.7 12.4,10.7"/>')

    def tick(q):
        px, py = ax.p(*q)
        return L([(px - 3, py + 3), (px + 3, py - 3)], "sm")

    a, b = (cx - 50, 50, 4), (cx + 50, 50, 4)
    dims = (ax.line([(cx - 50, 37, 4), (cx - 50, 54, 4)], "sm") + ax.line([(cx + 50, 37, 4), (cx + 50, 54, 4)], "sm")
            + ax.line([a, b], "sm") + tick(a) + tick(b))
    mx, my = ax.p(cx, 50, 4)
    dims += d.T("100", mx, my + 12, 10.5, "monom", "ink", "middle", 0.06)
    a, b = (cx - 68, -33, 4), (cx - 68, 33, 4)
    dims += (ax.line([(cx - 54, -33, 4), (cx - 72, -33, 4)], "sm") + ax.line([(cx - 54, 33, 4), (cx - 72, 33, 4)], "sm")
             + ax.line([a, b], "sm") + tick(a) + tick(b))
    mx, my = ax.p(cx - 68, 0, 4)
    dims += d.T("66", mx - 7, my + 3.5, 10.5, "monom", "ink", "end", 0.06)
    show("dims", 51, 63)
    tools.append(g("dims", dims))

    # ── 02 print: the shell grows a layer at a time ──
    cx = D
    back.append(ax.box(cx - 72, -72, -12, 8, 8, 82) + ax.box(cx + 64, -72, -12, 8, 8, 82)
                + ax.line([(cx + 68, -66, 70), (cx + 68, -66, 96)], "s")
                + ax.fy(cx + 48, -66, 116, '<g transform="translate(20 20)">' + g(
                    "spin", O(0, 0, 19, "f1") + O(0, 0, 15, "fb") + O(0, 0, 7, "f1") + O(0, 0, 2, "d")
                    + "".join(O(11 * math.cos(i * 2.094), 11 * math.sin(i * 2.094), 1.7, "f1") for i in range(3))) + "</g>")
                + ax.box(cx - 72, -72, 62, 144, 8, 8))
    layers = ""
    for k in range(5):
        inside, outside = shell(cx, 16 * (k + 1) / 5)
        show(f"ly{k}", 10 + k * 10, fade=1)
        layers += g(f"ly{k}", inside + outside)
    kf("wfo", [(0, "opacity:1"), (57, "opacity:1"), (64, "opacity:0"), (100, "opacity:0")], rest="opacity:0;")
    slot_print = g("adv", plate(cx) + g("wfo", "".join(edge(a, b) for a, b in edges(cx))) + layers)
    tip = ax.p(cx, 6, 27)
    head = (ax.box(cx - 9, -12, 38, 18, 18, 26) + ax.fy(cx - 9, 6, 64, O(9, 12, 5.5, "f3") + O(9, 12, 1.6, "d"))
            + ax.poly([(cx - 5, 6, 38), (cx + 5, 6, 38), (cx + 1.5, 6, 29), (cx - 1.5, 6, 29)], "f3")
            + O(tip[0], tip[1], 2.2, "da") + ax.box(cx - 6, -64, 64, 12, 66, 5)
            + ax.box(cx - 11, -74, 60, 22, 12, 12, ("f1", "f1", "f3")))
    sweep = [(0, -40), (5, -40), (15, 40), (25, -40), (35, 40), (45, -40), (55, 40), (64, -40), (100, -40)]
    kf("ph", [(t, tr(x)) for t, x in sweep], "ease-in-out")
    tools.append(g("ph", head))

    # ── 03 assemble: an arm lowers the board in, then the cover ──
    cx = 2 * D
    back.append(ax.box(cx - 8, -76, -12, 16, 16, 140))
    swap = 4 + 12 * ease_time(44 / 56)  # the moment the board dips below the rim
    kf("drop", [(0, tr(dz=56)), (4, tr(dz=56)), (16, tr()), (100, tr())], bez)
    kf("bin", [(0, "opacity:0"), (swap, "opacity:0"), (swap + 0.01, "opacity:1"), (100, "opacity:1")])
    kf("bout", [(0, "opacity:1"), (swap, "opacity:1"), (swap + 0.01, "opacity:0"), (93, "opacity:0"), (100, "opacity:1")],
       rest="opacity:0;")
    kf("carry", [(0, tr()), (4, tr()), (16, tr(dz=-56)), (89, tr(dz=-56)), (89.01, tr()), (100, tr())], bez)
    kf("cvm", [(0, tr(dz=40)), (36, tr(dz=40)), (50, tr()), (100, tr())], bez)
    show("cvo", 30, fade=4)
    grip = [(0, 0), (4, 0), (16, -56), (20, -56), (30, 0), (36, 0), (50, -40), (54, -40), (64, 0), (100, 0)]
    kf("grip", [(t, tr(dz=z)) for t, z in grip], bez)
    inside, outside = shell(cx)
    slot_assemble = g("adv", plate(cx) + inside + g("drop", g("bin", board(cx))) + outside
                      + g("cvm", g("cvo", cover(cx))))
    tools.append(g("carry", g("bout", board(cx, 64)))
                 + g("grip", ax.box(cx - 16, -11, 66, 32, 22, 3, ("f3", "f3", "f3")) + ax.box(cx - 2, -2, 69, 4, 4, 58))
                 + ax.box(cx - 6, -6, 70, 12, 12, 50) + ax.box(cx - 7, -60, 120, 14, 68, 8))

    # ── 04 test: a stylus taps the screen three times; each tap gets an answer and a tick ──
    cx = 3 * D
    hits = (11, 29, 47)  # the moments the stylus touches down
    rows = ""
    for i, hit in enumerate(hits):
        v = 18 + i * 9.5
        show(f"ok{i}", hit + 2.5, 63, fade=1)
        rows += R(10, v, (36, 46, 30)[i], 3.6, "dm", 1.8) + L([(68, v + 2), (71, v + 5), (77, v - 2.5)], f"sa ok{i}")
    show("pass", 53, 63)
    term = (R(4, 4, 88, 58, "f1", 2) + "".join(O(10 + i * 6, 10.5, 1.7, "dh") for i in range(3)) + rows
            + g("pass", R(10, 46, 36, 11, "da", 5.5) + d.T("PASS", 28, 54.1, 7, "monom", "on", "middle", 0.14)))
    back.append(ax.box(cx - 4, -75, -12, 8, 8, 72) + ax.box(cx - 48, -75, 58, 96, 7, 66) + ax.fy(cx - 48, -68, 124, term))
    ripples = ""
    for i, hit in enumerate(hits):
        kf(f"rp{i}", [(0, "transform:scale(.15);opacity:0"), (hit, "transform:scale(.15);opacity:0"),
                      (hit + 0.3, "transform:scale(.15);opacity:1"), (hit + 9, "transform:scale(1);opacity:0"),
                      (100, "transform:scale(1);opacity:0")], "ease-out", rest="opacity:0;")
        ripples += O(0, 0, 15, f"sa rp{i}")
    tools.append(ax.fz(cx - 50, -33, 26.2, f'<g transform="translate(79 47)">{ripples}</g>'))
    tip = ax.p(cx + 29, 14, 38)
    press = [(0, 0)] + [f for hit in hits for f in ((hit - 3, 0), (hit, -11.5), (hit + 3, 0))] + [(100, 0)]
    kf("tap", [(t, tr(dz=z)) for t, z in press], "ease-in-out")
    tools.append(g("tap", ax.box(cx + 26.5, 11.5, 39, 5, 5, 20, ("f1", "f1", "f3")) + O(tip[0], tip[1], 2.4, "da"))
                 + ax.box(cx + 25, -75, 51, 8, 7, 7) + ax.box(cx + 25, -68, 46, 8, 86, 5))
    kf("epd", [(0, "opacity:0"), (hits[0], "opacity:0"), (hits[0] + 0.5, "opacity:1"), (hits[0] + 2.5, "opacity:1"),
               (hits[0] + 3.5, "opacity:0"), (100, "opacity:0")], rest="opacity:0;")
    show("scr0", hits[0] + 3, fade=0.5)
    show("scr1", hits[1] + 0.5, fade=1)
    show("scr2", hits[2] + 0.5, fade=1)
    inside, outside = shell(cx)
    slot_test = g("adv", plate(cx) + inside + outside + cover(cx)
                   + on_screen(cx, R(0, 0, 78, 44, "d epd", 2) + "".join(g(f"scr{i}", part) for i, part in enumerate(lit))))

    # ── 05 film: camera, light, and a viewfinder around the finished thing ──
    cx = 4 * D
    apex = (cx + 35, -80, 66)
    cam = "".join(ax.line([apex, foot], "s") for foot in ((cx + 10, -64, FLOOR), (cx + 62, -66, FLOOR), (cx + 36, -108, FLOOR)))
    cam += ax.box(cx + 32, -83, 62, 6, 6, 10) + ax.box(cx + 6, -94, 72, 58, 28, 34)
    cam += ax.box(cx + 30, -90, 106, 20, 16, 6)
    cam += ax.fy(cx + 6, -66, 106, O(24, 17, 14, "f3") + O(50, 8, 2.6, "da blink") + R(45, 15, 8, 13, "f3", 1.5))
    cam += ax.fy(cx + 6, -60, 106, O(24, 17, 13.5, "f2")) + ax.fy(cx + 6, -55, 106, O(24, 17, 13.5, "f2"))
    cam += ax.fy(cx + 6, -52, 106, O(24, 17, 13.5, "f1") + O(24, 17, 9.5, "d") + O(24, 17, 5, "f3") + O(20.5, 13.5, 1.6, "f1"))
    kf("glow", [(0, "opacity:0"), (6, "opacity:0"), (10, "opacity:1"), (62, "opacity:1"), (66, "opacity:0"), (100, "opacity:0")])
    lamp = (ax.line([(cx - 54, -80, FLOOR), (cx - 54, -80, 70)], "s") + ax.box(cx - 76, -84, 66, 44, 6, 50)
            + ax.fy(cx - 76, -78, 116, R(4, 4, 36, 42, "f1", 2) + R(4, 4, 36, 42, "fb glow", 2)
                    + L([(4, 18), (40, 18)], "h") + L([(4, 32), (40, 32)], "h")))
    back.append(lamp + cam)
    kf("out", [(0, tr() + ";opacity:1"), (86, tr() + ";opacity:1;animation-timing-function:ease-in"),
               (100, tr(23, 0, -52) + ";opacity:0")])
    rim = 86 + 14 * (14 / 52) ** 0.5  # roughly when it has fallen below the crate's rim
    kf("over", [(0, "opacity:0"), (MOVE, "opacity:0"), (MOVE + 0.01, "opacity:1"), (rim, "opacity:1"),
                (rim + 0.01, "opacity:0"), (100, "opacity:0")], rest="opacity:0;")
    kf("under", [(0, "opacity:1"), (MOVE, "opacity:1"), (MOVE + 0.01, "opacity:0"), (rim, "opacity:0"),
                 (rim + 0.01, "opacity:1"), (100, "opacity:1")])
    slot_film = g("adv", g("out", g("under", closed(cx, True))))
    leaving = g("adv", g("out", g("over", closed(cx, True))))
    box = [ax.p(cx + sx * 50, sy * 33, z) for sx in (-1, 1) for sy in (-1, 1) for z in (4, 26)]
    bx0, by0 = min(q[0] for q in box) - 10, min(q[1] for q in box) - 10
    bx1, by1 = max(q[0] for q in box) + 10, max(q[1] for q in box) + 10
    arm = 13
    finder = "".join(L([(x, y + sy * arm), (x, y), (x + sx * arm, y)], "sa")
                     for x, sx in ((bx0, 1), (bx1, -1)) for y, sy in ((by0, 1), (by1, -1)))
    finder += O(bx0 + 9, by0 + 9, 3, "da blink") + d.T("REC", bx0 + 16, by0 + 12.4, 9, "monom", "acc", track=0.1)
    show("vf", 8, 60, fade=2)
    tools.append(g("vf", finder))

    # ── 06 share: it drops into a crate and the stars come back out ──
    c0 = x1 + 6
    inside, outside = ax.tub(c0, -50, FLOOR, 130, 100, -14 - FLOOR, 4)
    base.append(inside)
    front.append(outside + ax.fy(c0, 50, -14, star(65, 28, 15, "da")
                                 + L([(18, 44), (18, 14)], "s") + L([(12, 20), (18, 14), (24, 20)], "s")
                                 + L([(112, 44), (112, 14)], "s") + L([(106, 20), (112, 14), (118, 20)], "s")))
    sx, sy = ax.p(c0 + 65, 0, -14)
    front.append(leaving)
    for i, (on, drift, size) in enumerate(((3, -16, 9), (14, 12, 7), (25, -4, 8))):
        kf(f"st{i}", [(0, "transform:translate(0,0);opacity:0"), (on, "transform:translate(0,0);opacity:0"),
                      (on + 5, f"transform:translate({drift * 0.2:.1f}px,-14px);opacity:1"),
                      (on + 22, f"transform:translate({drift * 0.8:.1f}px,-62px);opacity:1"),
                      (on + 34, f"transform:translate({drift}px,-88px);opacity:0"),
                      (100, f"transform:translate({drift}px,-88px);opacity:0")], rest="opacity:0;")
        front.append(f'<g transform="translate({sx + drift * 0.6:.1f} {sy:.1f})">{g(f"st{i}", star(0, 0, size))}</g>')

    items += [slot_film, slot_test, slot_assemble, slot_print, slot_design, slot_in]
    labels = [ax.p(i * D, 52, -12) for i in range(5)] + [ax.p(c0 + 65, 50, FLOOR)]
    d.css.append(f".wf{{fill:none;stroke:{d.c['acc']};stroke-width:1.2}}"
                 f".shade{{fill:{d.c['hair']};opacity:.28}}.on{{fill:{d.c['bg']}}}"
                 f".cur{{fill:{d.c['ink']};stroke:{d.c['bg']};stroke-width:1.2;stroke-linejoin:round}}"
                 "@keyframes blink{50%{opacity:.25}}.blink{animation:blink 1.6s ease-in-out infinite}"
                 "@keyframes spin{to{transform:rotate(360deg)}}.spin{animation:spin 5s linear infinite}")
    return "".join(back[::-1] + base + items + tools + front), ax, labels


# ───────────────────────────── the hero ─────────────────────────────

def hero(theme, data):
    d = Doc(1280, 800, theme, "Enrique Neyra. Mechanical engineer and maker. I design it, build it, film it, "
                              "and share it.")
    d.panel(26)
    X = 64

    d.add(O(X + 5, 53.5, 4.5, "da blink"))
    d.t("BUILDING IN SAN DIEGO, CA", X + 22, 58, 12.5, "mono", "mute", track=0.16)
    d.t("FIG. 1", 1216, 58, 12.5, "mono", "acc", "end", track=0.16)
    d.t("HOW A PROJECT GETS MADE", 1216 - d.measure("FIG. 1", 12.5, "mono", 0.16) - 16, 58, 12.5, "mono", "mute",
        "end", track=0.16)

    d.t("Enrique Neyra", X - 6, 228, 138, "serif", "ink")
    d.t("Mechanical engineer and maker.", X, 290, 37, "italic", "ink")
    d.t("I design it, build it, film it, and share it.", X, 334, 37, "italic", "mute")

    # The line, scaled to span the panel and sit on its bottom-left corner.
    art, ax, labels = machine(d)
    (x0, y0), (x1, y1) = ax.lo, ax.hi
    k = (1280 - 2 * X) / (x1 - x0)
    tx, ty = X - x0 * k, 738 - y1 * k
    d.add(f'<g transform="translate({n(tx)} {n(ty)}) scale({k:.4f})">{art}</g>')
    for i, (px, py) in enumerate(labels):
        gx, gy = tx + px * k, ty + py * k + 25
        name = STAGES[i]
        w1 = d.measure(f"{i + 1:02d} ", 13, "monom", 0.14)
        w = w1 + d.measure(name, 13, "monom", 0.14)
        d.t(f"{i + 1:02d}", gx - w / 2, gy, 13, "monom", "acc", track=0.14)
        d.t(name, gx - w / 2 + w1 + 2, gy, 13, "monom", "ink", track=0.14)

    # Readouts, laid out like sensor tiles.
    cells = [
        ("GITHUB STARS", fmt(data["total_stars"])),
        ("YOUTUBE SUBS", fmt(data["youtube"]["subscribers"])),
        ("VIDEO VIEWS", fmt(data["youtube"]["total_views"])),
        ("FOLLOWERS", fmt(data["followers"])),
    ]
    cw, top = 148, 668
    left = 1216 - cw * 4 + 22
    for i, (label, value) in enumerate(cells):
        x = left + i * cw
        if i:
            d.add(L([(x - 22, top + 6), (x - 22, top + 78)], "h"))
        d.t(label, x, top + 16, 11.5, "mono", "mute", track=0.14)
        d.t(value, x - 2, top + 74, 50, "serif", "ink")

    d.css.append("@media (prefers-reduced-motion:reduce){*{animation:none!important}}")
    return d.render()


# ───────────────────────────── links ─────────────────────────────

LINKS = [
    ("youtube", "YouTube", "https://www.youtube.com/@Enrique-Neyra"),
    ("github", "Projects", "https://github.com/EnriqueNeyra?tab=repositories"),
    ("syntropy-labs", "Syntropy Labs", "https://syntropylabs.io"),
    ("linkedin", "LinkedIn", "https://www.linkedin.com/in/enriqueneyra/"),
]


def pill(theme, text):
    probe = Doc(10, 10, theme, text)
    tw = probe.measure(text.upper(), 14, "monom", 0.16)
    w = round(tw + 84)
    d = Doc(w, 56, theme, text)
    d.add(f'<rect class="panel" x="0.75" y="0.75" width="{w - 1.5}" height="54.5" rx="27.25"/>')
    d.t(text.upper(), 28, 33, 14, "monom", "ink", track=0.16)
    ax = w - 30
    d.add(L([(ax - 11, 33.5), (ax, 22.5)], "sa") + L([(ax - 8, 22.5), (ax, 22.5), (ax, 30.5)], "sa"))
    return d.render()


# ───────────────────────────── numbers ─────────────────────────────

def get(url, token=None, body=None):
    headers = {"User-Agent": "profile-readme-build", "Accept": "application/json, */*"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, data=json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read().decode()


def refresh(data):
    """Updates `data` in place. Each source fails on its own."""
    user = data["user"]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")

    def attempt(what, fn):
        try:
            fn()
        except Exception as err:  # keep the cached numbers
            print(f"  kept cached {what}: {err}", file=sys.stderr)

    def repos():
        found = json.loads(get(f"https://api.github.com/users/{user}/repos?per_page=100&type=owner", token))
        own = [r for r in found if not r["fork"]]
        data["stars"] = {r["name"]: r["stargazers_count"] for r in own}
        data["total_stars"] = sum(data["stars"].values())

    def followers():
        data["followers"] = json.loads(get(f"https://api.github.com/users/{user}", token))["followers"]

    def channel():
        page = get(f"https://www.youtube.com/channel/{data['youtube']['channel_id']}/about")
        subs = re.search(r'"([\d.]+) (thousand|million) subscribers', page)
        views = re.search(r'"viewCountText":"([\d,]+) views"', page)
        if not (subs or views):
            raise ValueError("no counts on the channel page")
        if subs:
            data["youtube"]["subscribers"] = round(float(subs.group(1)) * (1e3 if subs.group(2) == "thousand" else 1e6))
        if views:
            data["youtube"]["total_views"] = int(views.group(1).replace(",", ""))

    attempt("stars", repos)
    attempt("followers", followers)
    attempt("YouTube numbers", channel)


def main():
    data = json.loads(DATA.read_text())
    if "--offline" not in sys.argv:
        refresh(data)
        DATA.write_text(json.dumps(data, indent=2) + "\n")
    OUT.mkdir(exist_ok=True)
    files = {}
    for theme in THEMES:
        files[f"hero-{theme}.svg"] = hero(theme, data)
        for slug, text, _ in LINKS:
            files[f"link-{slug}-{theme}.svg"] = pill(theme, text)
    for old in OUT.glob("*.svg"):
        if old.name not in files:
            old.unlink()
    for name, svg in files.items():
        (OUT / name).write_text(svg)
    print(f"wrote {len(files)} files, {sum(len(s) for s in files.values()) // 1024} KB")


if __name__ == "__main__":
    main()
