"""Procedural sample clips for the EditKaro demo (no real footage). Writes raw frames to ffmpeg."""
import math, random, subprocess, sys
import cairocffi as cairo

W, H, FPS, SEC = 540, 960, 30, 6


def pipe(out):
    return subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
                             "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                             "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)


def lin(ctx, y0, y1, stops):
    g = cairo.LinearGradient(0, y0, 0, y1)
    for o, c in stops:
        g.add_color_stop_rgb(o, *c)
    return g


def sunset(ctx, t):
    ctx.set_source(lin(ctx, 0, H * .62, [(0, (.16, .07, .32)), (.55, (.93, .38, .30)), (1, (1, .78, .42))]))
    ctx.paint()
    sy = H * .50 + t * 22
    g = cairo.RadialGradient(W / 2, sy, 10, W / 2, sy, 260)
    g.add_color_stop_rgba(0, 1, .95, .7, .9); g.add_color_stop_rgba(1, 1, .6, .3, 0)
    ctx.set_source(g); ctx.paint()
    ctx.set_source_rgb(1, .93, .7); ctx.arc(W / 2, sy, 70, 0, 2 * math.pi); ctx.fill()
    sea = H * .62
    ctx.set_source(lin(ctx, sea, H, [(0, (.35, .17, .35)), (1, (.06, .05, .16))]))
    ctx.rectangle(0, sea, W, H - sea); ctx.fill()
    for i in range(40):  # sun glitter on water
        y = sea + 8 + i * 9
        a = .55 * (1 - i / 40)
        w = 30 + 140 * (1 - i / 40) * (0.6 + 0.4 * math.sin(t * 5 + i))
        ctx.set_source_rgba(1, .85, .55, a)
        ctx.rectangle(W / 2 - w / 2 + 12 * math.sin(t * 3 + i * .7), y, w, 2.5); ctx.fill()
    # palm silhouette
    ctx.set_source_rgb(.04, .02, .07)
    ctx.move_to(40, H); ctx.curve_to(70, H * .8, 95, H * .62, 120, H * .5); ctx.line_to(132, H * .5)
    ctx.curve_to(110, H * .64, 90, H * .8, 72, H); ctx.close_path(); ctx.fill()
    for k in range(7):
        ang = -2.9 + k * .45 + .05 * math.sin(t * 2 + k)
        ctx.move_to(126, H * .5)
        ctx.curve_to(126 + 60 * math.cos(ang - .3), H * .5 + 60 * math.sin(ang - .3) - 10,
                     126 + 130 * math.cos(ang), H * .5 + 130 * math.sin(ang) + 30,
                     126 + 150 * math.cos(ang), H * .5 + 150 * math.sin(ang) + 60)
        ctx.set_line_width(9); ctx.stroke()


def make_bokeh(seed):
    r = random.Random(seed)
    return [(r.random() * W, r.random() * H, 15 + r.random() * 60, r.choice([(1, .7, .3), (1, .4, .6), (.4, .7, 1), (1, .9, .6), (.7, .5, 1)]),
             r.random() * 6, .2 + r.random() * .5) for _ in range(70)]


BOKEH = make_bokeh(3)


def city(ctx, t):
    ctx.set_source(lin(ctx, 0, H, [(0, (.03, .03, .1)), (1, (.12, .05, .18))])); ctx.paint()
    for x, y, rad, c, ph, a in BOKEH:
        xx = (x + t * 25 * (rad / 40)) % (W + 120) - 60
        al = a * (.6 + .4 * math.sin(t * 2 + ph))
        g = cairo.RadialGradient(xx, y, rad * .2, xx, y, rad)
        g.add_color_stop_rgba(0, *c, al); g.add_color_stop_rgba(.8, *c, al * .7); g.add_color_stop_rgba(1, *c, 0)
        ctx.set_source(g); ctx.arc(xx, y, rad, 0, 2 * math.pi); ctx.fill()
    # skyline
    r = random.Random(9); x = -20
    while x < W:
        bw, bh = 40 + r.random() * 60, H * (.15 + r.random() * .3)
        ctx.set_source_rgb(.02, .02, .05); ctx.rectangle(x, H - bh, bw, bh); ctx.fill()
        for wy in range(int(H - bh + 10), H - 10, 16):
            for wx in range(int(x + 6), int(x + bw - 6), 12):
                if r.random() < .35:
                    on = .5 + .5 * math.sin(t * 1.5 + wx * .3 + wy)
                    ctx.set_source_rgba(1, .85, .5, .25 + .5 * on); ctx.rectangle(wx, wy, 5, 7); ctx.fill()
        x += bw + 4


STARS = [(random.Random(i).random() * W, random.Random(i + 99).random() * H * .5) for i in range(120)]


def mountains(ctx, t):
    ctx.set_source(lin(ctx, 0, H, [(0, (.05, .08, .2)), (.5, (.35, .45, .65)), (1, (.9, .75, .6))])); ctx.paint()
    for i, (x, y) in enumerate(STARS):
        ctx.set_source_rgba(1, 1, 1, .3 + .3 * math.sin(t * 3 + i)); ctx.arc(x, y, 1.3, 0, 7); ctx.fill()
    layers = [(.42, (.22, .26, .42), 8, .004), (.55, (.15, .17, .3), 18, .007), (.7, (.08, .09, .18), 35, .011), (.85, (.03, .03, .08), 60, .017)]
    for base, col, sp, fq in layers:
        ctx.set_source_rgb(*col); ctx.move_to(0, H)
        for x in range(0, W + 6, 6):
            xx = x + t * sp
            y = H * base - 90 * (math.sin(xx * fq) * .6 + math.sin(xx * fq * 2.7 + 1) * .3 + math.sin(xx * fq * 6.1) * .1)
            ctx.line_to(x, y)
        ctx.line_to(W, H); ctx.close_path(); ctx.fill()
        ctx.set_source(lin(ctx, H * base - 40, H * base + 80, [(0, (1, 1, 1))]));
        g = cairo.LinearGradient(0, H * base - 30, 0, H * base + 60)
        g.add_color_stop_rgba(0, .9, .85, .9, 0); g.add_color_stop_rgba(1, .9, .85, .9, .18)
        ctx.set_source(g); ctx.rectangle(0, H * base - 30, W, 90); ctx.fill()


def neon(ctx, t):
    ctx.set_source_rgb(.02, .0, .05); ctx.paint()
    for i in range(14):
        z = ((i - t * 2.2) % 14) / 14  # 0 near .. 1 far
        s = 40 + (1 - z) ** 2.2 * 900
        hue = (i * .13 + t * .1) % 1
        c = [(1, .2, .7), (.2, .8, 1), (.7, .3, 1), (1, .6, .2)][i % 4]
        cx, cy = W / 2 + 40 * math.sin(t + z * 3), H / 2 + 60 * math.cos(t * .8 + z * 3)
        for lw, al in ((14, .12), (6, .35), (2.2, .95)):
            ctx.set_source_rgba(*c, al * (1 - z * .6)); ctx.set_line_width(lw * (1 - z * .7))
            rr = s * .12
            x0, y0, w, h = cx - s / 2, cy - s * .8, s, s * 1.6
            ctx.new_path(); ctx.arc(x0 + rr, y0 + rr, rr, math.pi, 1.5 * math.pi); ctx.arc(x0 + w - rr, y0 + rr, rr, 1.5 * math.pi, 2 * math.pi)
            ctx.arc(x0 + w - rr, y0 + h - rr, rr, 0, .5 * math.pi); ctx.arc(x0 + rr, y0 + h - rr, rr, .5 * math.pi, math.pi); ctx.close_path(); ctx.stroke()


SPARKS = []


def fireworks(ctx, t):
    ctx.set_source(lin(ctx, 0, H, [(0, (.02, .02, .07)), (1, (.08, .04, .12))])); ctx.paint()
    r = random.Random(5)
    for k in range(6):
        t0 = k * .9; age = t - t0
        if age < 0 or age > 2.6:
            continue
        cx, cy = 80 + r.random() * (W - 160), 150 + r.random() * H * .4
        c = r.choice([(1, .4, .4), (1, .85, .3), (.4, .8, 1), (.9, .5, 1), (.5, 1, .6)])
        fade = max(0, 1 - age / 2.6)
        for j in range(48):
            a = j / 48 * 2 * math.pi
            d = 210 * (1 - math.exp(-age * 2.2))
            x, y = cx + math.cos(a) * d, cy + math.sin(a) * d + 40 * age * age
            g = cairo.RadialGradient(x, y, 0, x, y, 9)
            g.add_color_stop_rgba(0, *c, fade); g.add_color_stop_rgba(1, *c, 0)
            ctx.set_source(g); ctx.arc(x, y, 9, 0, 7); ctx.fill()
    ctx.set_source_rgb(.01, .01, .03)  # crowd silhouette
    ctx.move_to(0, H)
    for x in range(0, W + 10, 10):
        ctx.line_to(x, H - 70 - 25 * abs(math.sin(x * .09)) - 10 * math.sin(x * .3))
    ctx.line_to(W, H); ctx.close_path(); ctx.fill()


SCENES = {"sunset_beach": sunset, "city_lights": city, "mountains": mountains, "neon_tunnel": neon, "fireworks": fireworks}

if __name__ == "__main__":
    outdir = sys.argv[1]
    names = sys.argv[2:] or list(SCENES)
    for name in names:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        p = pipe(f"{outdir}/{name}.mp4")
        for f in range(FPS * SEC):
            ctx = cairo.Context(surf)
            SCENES[name](ctx, f / FPS)
            p.stdin.write(bytes(surf.get_data()))
        p.stdin.close(); p.wait()
        print(name, "done", flush=True)
