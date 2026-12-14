"""EditKaro engine: everything video happens here, using only ffmpeg + numpy.

- probe(path)            -> duration, size, fps, has_audio
- analyze_clip(path)     -> per-second quality, best segments ("kaunsa shot achha hai")
- analyze_music(path)    -> bpm, beat times, energy per beat
- auto_edit(...)         -> builds a beat-synced timeline from the best segments
- render(plan, ...)      -> one ffmpeg command: cuts, speed, motion, transitions,
                            colour look / LUT, text, beat effects, music mix
"""
import json, math, os, re, shutil, subprocess, sys, tempfile, threading

import numpy as np

_LOCAL_BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg", "bin")
if os.path.isdir(_LOCAL_BIN):  # portable ffmpeg downloaded by start.bat
    os.environ["PATH"] = _LOCAL_BIN + os.pathsep + os.environ.get("PATH", "")
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
NOWIN = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW on Windows

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".3gp", ".mts"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# ---------------------------------------------------------------- vocabularies
TRANSITIONS = [
    "cut", "fade", "fadeblack", "fadewhite", "dissolve", "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "slideup", "slidedown", "smoothleft", "smoothright", "smoothup", "smoothdown",
    "circleopen", "circleclose", "circlecrop", "rectcrop", "radial", "pixelize", "zoomin", "distance",
    "hblur", "squeezeh", "squeezev", "diagtl", "diagbr", "hlslice", "vuslice", "horzopen", "vertopen",
]
MOTIONS = ["none", "zoom_in", "zoom_out", "pan_left", "pan_right", "punch", "shake"]
TEXT_ANIMS = ["none", "fade", "slide_up", "pop", "typewriter"]
EFFECTS = ["vignette", "grain", "letterbox", "beat_flash", "glow", "sharpen", "blur_bg"]

# colour looks (Premiere Lumetri / DaVinci style presets, done with eq + colorbalance + curves)
LOOKS = {
    "none": "",
    "cinematic": "colorbalance=rs=-0.05:gs=-0.02:bs=0.08:rh=0.08:gh=0.02:bh=-0.08,eq=contrast=1.12:saturation=1.05,curves=master='0/0.03 0.5/0.48 1/0.97'",
    "teal_orange": "colorbalance=rs=-0.12:gs=0.0:bs=0.12:rh=0.14:gh=0.03:bh=-0.12,eq=contrast=1.15:saturation=1.15",
    "warm": "colorbalance=rm=0.08:gm=0.02:bm=-0.08,eq=saturation=1.1:gamma=1.02",
    "cool": "colorbalance=rm=-0.06:bm=0.08,eq=saturation=1.0",
    "vintage": "curves=preset=vintage,eq=saturation=0.85,noise=alls=8:allf=t",
    "bw": "hue=s=0,eq=contrast=1.2",
    "vivid": "eq=saturation=1.45:contrast=1.1",
    "moody": "eq=brightness=-0.05:contrast=1.2:saturation=0.75,colorbalance=bs=0.06:bm=0.04",
    "bright": "eq=brightness=0.06:contrast=1.05:saturation=1.15:gamma=1.05",
    "film": "curves=preset=strong_contrast,colorbalance=rh=0.05:bh=-0.04,eq=saturation=0.95,noise=alls=6:allf=t",
    "pastel": "eq=saturation=0.7:brightness=0.05:contrast=0.9,colorbalance=rh=0.04:bh=0.05",
    "neon": "eq=saturation=1.6:contrast=1.2,colorbalance=rh=0.1:bh=0.15:gs=-0.05",
    "wedding": "eq=brightness=0.04:saturation=1.05:contrast=0.95:gamma=1.04,colorbalance=rh=0.05:gh=0.02",
}
ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}


_FF_MAJOR = None


def ffmpeg_major():
    """ffmpeg 7+ removed -filter_complex_script (use -/filter_complex file)."""
    global _FF_MAJOR
    if _FF_MAJOR is None:
        try:
            out = subprocess.run([FFMPEG, "-version"], capture_output=True, creationflags=NOWIN).stdout.decode("utf-8", "ignore")
            m = re.search(r"ffmpeg version n?(\d+)", out)
            _FF_MAJOR = int(m.group(1)) if m else 7  # git/master builds -> assume new
        except Exception:
            _FF_MAJOR = 7
    return _FF_MAJOR


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, creationflags=NOWIN, **kw)


def kind_of(path):
    e = os.path.splitext(path)[1].lower()
    return "video" if e in VIDEO_EXT else "audio" if e in AUDIO_EXT else "image" if e in IMAGE_EXT else "other"


# ---------------------------------------------------------------- probe
_PROBE_CACHE = {}


def probe(path):
    try:
        key = (path, os.path.getmtime(path), os.path.getsize(path))
    except OSError:
        key = None
    if key and key in _PROBE_CACHE:
        return dict(_PROBE_CACHE[key])
    info = _probe(path)
    if key:
        _PROBE_CACHE[key] = dict(info)
    return info


def _probe(path):
    r = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 30.0, "has_audio": False, "has_video": False}
    try:
        j = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
    except ValueError:
        return info
    info["duration"] = float(j.get("format", {}).get("duration") or 0)
    for s in j.get("streams", []):
        if s.get("codec_type") == "video" and not info["has_video"]:
            info["has_video"] = True
            w, h = int(s.get("width") or 0), int(s.get("height") or 0)
            rot = 0
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = abs(int(float(sd["rotation"])))
            rot = rot or abs(int(float((s.get("tags") or {}).get("rotate", 0) or 0)))
            if rot in (90, 270):
                w, h = h, w
            info["width"], info["height"] = w, h
            fr = s.get("avg_frame_rate") or s.get("r_frame_rate") or "30/1"
            try:
                a, b = fr.split("/")
                info["fps"] = round(float(a) / float(b), 3) if float(b) else 30.0
            except ValueError:
                pass
            if not info["duration"]:
                info["duration"] = float(s.get("duration") or 0)
        elif s.get("codec_type") == "audio":
            info["has_audio"] = True
    return info


def thumbnail(path, out, t=None):
    p = probe(path)
    t = min(p["duration"] * 0.3, 2.0) if t is None else t
    run([FFMPEG, "-y", "-v", "error", "-ss", f"{max(0, t):.2f}", "-i", path, "-frames:v", "1",
         "-vf", "scale=320:-2", "-q:v", "5", out])
    return os.path.exists(out)


# ---------------------------------------------------------------- clip analysis
def analyze_clip(path, fps=4):
    """Look at the clip 4x per second in tiny greyscale and score each second:
    sharpness (not blurry), exposure (not too dark/bright), motion (something happening),
    stability (not too shaky). Returns best segments to use in an edit."""
    p = probe(path)
    if p["duration"] <= 0 or not p["has_video"]:
        return {"duration": p["duration"], "score": 0, "best": [], "per_sec": [], "summary": "video nahi mila"}
    W, H = 96, 54
    r = run([FFMPEG, "-v", "error", "-i", path, "-vf", f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=disable,format=gray",
             "-f", "rawvideo", "-"])
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (W * H)
    if n < 2:
        return {"duration": p["duration"], "score": 5, "best": [[0, round(p["duration"], 2)]], "per_sec": [], "summary": "chhota clip"}
    fr = raw[: n * W * H].reshape(n, H, W).astype(np.float32)
    bright = fr.mean(axis=(1, 2))
    lap = np.abs(fr[:, 1:-1, 1:-1] * 4 - fr[:, :-2, 1:-1] - fr[:, 2:, 1:-1] - fr[:, 1:-1, :-2] - fr[:, 1:-1, 2:])
    sharp = lap.mean(axis=(1, 2))
    diff = np.r_[0, np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))]
    # global shake: shift between frames estimated by mean-profile cross-correlation
    shake = np.zeros(n)
    prof_x, prof_y = fr.mean(axis=1), fr.mean(axis=2)
    for i in range(1, n):
        best = 0
        for axis_prof in (prof_x, prof_y):
            a, b = axis_prof[i - 1] - axis_prof[i - 1].mean(), axis_prof[i] - axis_prof[i].mean()
            c = [np.dot(a[max(0, s):len(a) + min(0, s)], b[max(0, -s):len(b) - max(0, s)]) for s in range(-4, 5)]
            best = max(best, abs(int(np.argmax(c)) - 4))
        shake[i] = best
    # scene cuts inside the clip
    scene = np.where(diff > max(25.0, diff.mean() * 4))[0]

    secs = int(math.ceil(n / fps))
    per = []
    sharp_ref = 12.0  # absolute: laplacian mean of a crisp 96x54 frame
    for s in range(secs):
        sl = slice(s * fps, min(n, (s + 1) * fps))
        b, sh, mo, sk = bright[sl].mean(), sharp[sl].mean(), diff[sl].mean(), shake[sl].mean()
        expo = 1 - min(1, abs(b - 118) / 118)  # 0..1
        sharpness = min(1, sh / sharp_ref)
        motion = min(1, mo / 12)
        stable = 1 - min(1, sk / 3)
        q = 10 * (0.3 * sharpness + 0.3 * expo + 0.2 * (0.3 + 0.7 * motion) + 0.2 * stable)
        per.append({"t": s, "q": round(float(q), 2), "bright": round(float(b), 1), "motion": round(float(motion), 2),
                    "sharp": round(float(sharpness), 2), "stable": round(float(stable), 2)})
    qs = np.array([x["q"] for x in per])
    # best windows (2-4 s) avoiding internal scene cuts
    best, used = [], np.zeros(secs, bool)
    cut_secs = set(int(i / fps) for i in scene)
    for _ in range(4):
        win = min(3, secs)
        cand = None
        for st in range(0, secs - win + 1):
            if used[st:st + win].any() or any(c in cut_secs for c in range(st + 1, st + win)):
                continue
            v = qs[st:st + win].mean()
            if cand is None or v > cand[0]:
                cand = (v, st)
        if cand is None or cand[0] < 4:
            break
        st = cand[1]
        used[st:st + win] = True
        best.append([float(st), float(min(p["duration"], st + win)), round(float(cand[0]), 1)])
    best.sort(key=lambda x: -x[2])
    score = round(float(np.mean(sorted(qs)[-max(1, len(qs) // 2):])), 1)
    notes = []
    if bright.mean() < 60: notes.append("andhera hai")
    if bright.mean() > 200: notes.append("zyada bright")
    if np.median(sharp) < sharp_ref * 0.4: notes.append("thoda blur")
    if shake.mean() > 1.5: notes.append("hilta hua")
    if diff.mean() > 8: notes.append("action wala")
    elif diff.mean() < 2: notes.append("shant / static")
    summary = (", ".join(notes) or "theek-thaak") + f" · best {best[0][0]:.0f}-{best[0][1]:.0f}s" if best else ", ".join(notes) or "ok"
    col = color_stats(path)
    return {"duration": round(p["duration"], 2), "width": p["width"], "height": p["height"], "has_audio": p["has_audio"], "color": col,
            "score": score, "best": best, "per_sec": per, "scene_cuts": [round(i / fps, 2) for i in scene],
            "energy": round(float(min(1, diff.mean() / 10)), 2), "summary": summary}


def color_stats(path, fps=1.0, start=0.0, dur=None):
    """Average look of a clip: brightness, contrast, saturation, warmth, tint (for colour matching)."""
    W, H = 48, 27
    cmd = [FFMPEG, "-v", "error", "-ss", f"{start:.2f}"] + (["-t", f"{dur:.2f}"] if dur else []) + [
        "-i", path, "-vf", f"fps={fps},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = np.frombuffer(run(cmd).stdout, np.uint8)
    n = raw.size // (W * H * 3)
    if n < 1:
        return None
    f = raw[: n * W * H * 3].reshape(n, H, W, 3).astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    mx, mn = f.max(-1), f.min(-1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    return {"luma": round(float(luma.mean()), 1), "contrast": round(float(luma.std()), 1), "sat": round(float(sat.mean()), 3),
            "warm": round(float((r - b).mean()), 1), "tint": round(float((g - (r + b) / 2).mean()), 1)}


# ---------------------------------------------------------------- reference clip ("isko waisa bana do")
def analyze_reference(path):
    """Learn the 'style' of a reference edit: aspect, shot lengths (cut rhythm), transitions,
    colour look, energy, and whether cuts follow the music beat."""
    p = probe(path)
    W, H, fps = 64, 36, 10
    raw = np.frombuffer(run([FFMPEG, "-v", "error", "-i", path, "-vf", f"fps={fps},scale={W}:{H}", "-f", "rawvideo",
                             "-pix_fmt", "rgb24", "-"]).stdout, np.uint8)
    n = raw.size // (W * H * 3)
    if n < 4:
        return {"error": "reference clip padh nahi paya"}
    f = raw[: n * W * H * 3].reshape(n, H, W, 3).astype(np.float32)
    luma = f.mean(axis=(1, 2, 3))
    # colour-histogram difference between consecutive frames -> hard cuts
    q = (f // 64).astype(np.int32)
    idx = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
    hist = np.stack([np.bincount(i.ravel(), minlength=64) for i in idx]).astype(np.float32) / (W * H)
    hd = np.r_[0, np.abs(np.diff(hist, axis=0)).sum(1) / 2]
    pix = np.r_[0, np.abs(np.diff(f, axis=0)).mean(axis=(1, 2, 3))]
    thr = max(0.3, float(np.median(hd)) * 8)
    cuts, trans = [], []
    i = 1
    while i < n:
        if hd[i] > thr:
            dark = luma[max(0, i - 3):i + 4].min() < 12  # dips to black around the cut = fade-to-black
            cuts.append(i / fps); trans.append("fadeblack" if dark else "cut"); i += 3; continue
        # gradual change over ~0.3-1s without a hard cut = fade / dissolve
        if i + 6 < n and hd[i:i + 6].sum() > thr * 1.6 and hd[i:i + 6].max() < thr:
            dark = luma[i:i + 6].min() < 18
            cuts.append((i + 3) / fps); trans.append("fadeblack" if dark else "dissolve"); i += 8; continue
        i += 1
    bounds = [0.0] + cuts + [n / fps]
    shots = [round(b - a, 2) for a, b in zip(bounds[:-1], bounds[1:]) if b - a > 0.15]
    ar = (p["width"] / p["height"]) if p["height"] else 9 / 16
    aspect = min(ASPECTS, key=lambda k: abs(ASPECTS[k][0] / ASPECTS[k][1] - ar))
    col = color_stats(path, fps=2)
    motion = float(np.mean(pix))
    res = {"duration": round(p["duration"], 2), "aspect": aspect, "shots": shots, "transitions": trans,
           "avg_shot": round(float(np.mean(shots)), 2) if shots else p["duration"], "cuts": [round(c, 2) for c in cuts],
           "color": col, "motion": round(min(1, motion / 12), 2), "has_audio": p["has_audio"]}
    if p["has_audio"]:
        m = analyze_music(path)
        res["bpm"] = m["bpm"]
        if m["beats"] and cuts:
            near = [min(abs(c - b) for b in m["beats"]) for c in cuts]
            res["beat_synced"] = bool(np.mean(np.array(near) < 0.08) > 0.6)
    a = res["avg_shot"]
    res["style"] = "reel" if a < 0.8 else "energetic" if a < 1.8 else "calm" if a < 4 else "cinematic"
    fades = sum(t != "cut" for t in trans)
    res["summary"] = (f"{len(shots)} shots, avg {a:.1f}s/shot ({res['style']}), {aspect}, "
                      f"{'zyada fade/dissolve' if fades > len(trans) / 3 else 'mostly hard cuts'}"
                      + (f", {res['bpm']} BPM" + (" beat-synced" if res.get("beat_synced") else "") if res.get("bpm") else ""))
    return res


def match_color(ref_col, clip_cols):
    """eq/colorbalance values that push our clips' average look towards the reference."""
    cs = [c for c in clip_cols if c]
    if not ref_col or not cs:
        return {"preset": "none"}
    avg = {k: float(np.mean([c[k] for c in cs])) for k in ("luma", "contrast", "sat", "warm", "tint")}
    clamp = lambda v, a, b: round(max(a, min(b, v)), 3)
    return {"preset": "none",
            "brightness": clamp((ref_col["luma"] - avg["luma"]) / 255 * 0.8, -0.25, 0.25),
            "contrast": clamp(ref_col["contrast"] / max(1, avg["contrast"]), 0.75, 1.4),
            "saturation": clamp(ref_col["sat"] / max(0.02, avg["sat"]), 0.0, 1.8),
            "temperature": clamp((ref_col["warm"] - avg["warm"]) / 60, -1, 1),
            "matched_to_reference": True}


def reference_edit(clips_info, ref, music=None, target=None):
    """Re-create the reference's cut rhythm + transitions with our best shots (snapped to beats if a song is set)."""
    shots = ref.get("shots") or [2.0]
    trans = (ref.get("transitions") or []) + ["cut"]
    by_file = {}
    for f, a in sorted(clips_info.items(), key=lambda x: -x[1].get("score", 0)):
        if a.get("score", 0) >= 4.5 or len(clips_info) == 1:  # skip really bad clips (dark/blurry)
            by_file[f] = [(f, b[0], b[1]) for b in a.get("best") or []]
    pool = []
    while any(by_file.values()):  # alternate clips so the same shot never repeats back-to-back
        for f in list(by_file):
            if by_file[f]:
                pool.append(by_file[f].pop(0))
    if not pool:
        return []
    beats = (music or {}).get("beats") or []
    target = target or min(ref.get("duration") or 30, (music or {}).get("duration") or 999)
    segs, t, k = [], 0.0, 0
    motion = "punch" if ref.get("motion", 0) > 0.5 and ref.get("avg_shot", 2) < 1.5 else "zoom_in" if ref.get("avg_shot", 2) > 3 else "none"
    while t < target - 0.2:
        d = shots[k % len(shots)]
        if beats:  # snap the cut to the nearest beat
            j = int(np.argmin([abs((t + d) - b) for b in beats]))
            if beats[j] > t + 0.25:
                d = beats[j] - t
        d = max(0.3, min(d, target - t))
        tr = trans[(k - 1) % len(trans)] if k else "cut"
        td = 0.4 if tr != "cut" else 0.0
        f, s, e = pool[k % len(pool)]
        cd = clips_info[f]["duration"]
        need = d + td
        s = max(0.0, min(s, cd - need))
        e = min(cd, s + need)
        seg = {"file": f, "in": round(s, 3), "out": round(e, 3), "speed": 1.0, "motion": motion if k % 2 == 0 else "none",
               "transition": tr if tr in TRANSITIONS else "fade", "trans_dur": td}
        if e - s < need - 0.05:
            seg["speed"] = round(max(0.5, (e - s) / need), 3)
        segs.append(seg)
        t += d
        k += 1
    return segs


# ---------------------------------------------------------------- frames for the AI to look at
def keyframes(path, times, width=384, q=6):
    """Small JPEG frames at the given times (fast seek, one ffmpeg call each)."""
    out = []
    for t in times:
        r = run([FFMPEG, "-v", "error", "-ss", f"{max(0, t):.2f}", "-i", path, "-frames:v", "1",
                 "-vf", f"scale={width}:-2", "-q:v", str(q), "-f", "image2pipe", "-vcodec", "mjpeg", "-"])
        if r.stdout:
            out.append((round(float(t), 2), r.stdout))
    return out


def sample_times(duration, n=8):
    if duration <= 0:
        return [0.0]
    n = max(2, min(n, int(duration * 2) or 2))
    return [round(duration * (i + 0.5) / n, 2) for i in range(n)]


def qa_fix(plan, infos):
    """Free (no-AI) checks every editor does: no same shot back-to-back, no near-duplicate moments,
    no terrible clips. Returns (plan, notes)."""
    notes, clips = [], plan.get("clips") or []
    # 1) same clip back-to-back -> swap with a later different clip
    for i in range(1, len(clips)):
        if clips[i]["file"] == clips[i - 1]["file"]:
            for k in range(i + 1, len(clips)):
                if clips[k]["file"] != clips[i - 1]["file"] and (i + 1 >= len(clips) or clips[k]["file"] != clips[i + 1]["file"]):
                    clips[i], clips[k] = clips[k], clips[i]
                    notes.append("same")
                    break
    # 2) the very same moment used twice -> shift the second one to another good window of that clip
    seen = {}
    for i, c in enumerate(clips):
        key = (c["file"], round(c["in"]))
        if key in seen:
            a = infos.get(c["file"]) or {}
            d = c["out"] - c["in"]
            for b in a.get("best") or []:
                if abs(b[0] - c["in"]) > 1.5 and b[1] - b[0] >= d * 0.8:
                    c["in"], c["out"] = round(b[0], 3), round(min(b[1], b[0] + d), 3)
                    notes.append("repeat")
                    break
        seen[(c["file"], round(c["in"]))] = i
    # 3) warn about weak clips
    same, rep = notes.count("same"), notes.count("repeat")
    notes = ([f"{same} jagah same clip lagatar thi, order badla"] if same else []) + \
            ([f"{rep} shots mein same moment repeat tha, naya hissa lagaya"] if rep else [])
    weak = sorted({c["file"] for c in clips if (infos.get(c["file"]) or {}).get("score", 10) < 4.5})
    if weak:
        notes.append("kamzor shots: " + ", ".join(weak))
    plan["clips"] = clips
    return plan, notes


# ---------------------------------------------------------------- music / beats
def analyze_music(path, sr=22050):
    """Find tempo (BPM) and beat times with a small spectral-flux + autocorrelation tracker."""
    r = run([FFMPEG, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"])
    y = np.frombuffer(r.stdout, dtype=np.float32)
    dur = len(y) / sr
    if len(y) < sr:
        return {"duration": dur, "bpm": 0, "beats": [], "energy": [], "drops": []}
    hop, nfft = 512, 2048
    nfr = 1 + (len(y) - nfft) // hop
    idx = np.arange(nfft)[None, :] + hop * np.arange(nfr)[:, None]
    win = np.hanning(nfft).astype(np.float32)
    mag = np.empty((nfr, nfft // 2 + 1), np.float32)
    for i in range(0, nfr, 2048):  # chunked to keep memory low
        mag[i:i + 2048] = np.abs(np.fft.rfft(y[idx[i:i + 2048]] * win, axis=1))
    logm = np.log1p(10 * mag)
    flux = np.maximum(0, np.diff(logm, axis=0)).sum(axis=1)
    flux = np.r_[0, flux]
    flux -= np.convolve(flux, np.ones(16) / 16, mode="same")
    flux = np.maximum(flux, 0)
    flux /= flux.max() + 1e-9
    fps = sr / hop
    # tempo via autocorrelation in 70..180 BPM, with a soft preference around 120
    ac = np.correlate(flux, flux, mode="full")[len(flux) - 1:]
    lags = np.arange(len(ac))
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 70)
    bpm_l = 60 * fps / np.maximum(lags[lo:hi], 1)
    weight = np.exp(-0.5 * (np.log2(bpm_l / 120) / 0.9) ** 2)
    lag = lo + int(np.argmax(ac[lo:hi] * weight))
    period = lag
    # dynamic-programming beat tracking (Ellis 2007)
    score = flux.copy()
    back = np.full(len(flux), -1)
    lo_w, hi_w = int(period * 0.8), int(period * 1.25) + 1
    for i in range(hi_w, len(flux)):
        prev = np.arange(i - hi_w, i - lo_w)
        pen = -2.0 * (np.log((i - prev) / period)) ** 2
        cand = score[prev] + pen
        j = int(np.argmax(cand))
        score[i] = flux[i] + cand[j]
        back[i] = prev[j]
    i = int(np.argmax(score[-period * 2:])) + len(score) - period * 2
    beats = []
    while i >= 0:
        beats.append(i)
        i = back[i]
    beats = beats[::-1]
    # snap every beat to the strongest onset within +-70 ms (DP grid can sit between hits)
    rad = max(1, int(0.07 * fps))
    beats = [b - rad + int(np.argmax(flux[max(0, b - rad):b + rad + 1])) if b - rad >= 0 else b for b in beats]
    beats = (np.array(sorted(set(beats))) * hop + 0.75 * nfft) / sr  # onset shows at the window's leading edge
    if len(beats) > 4:
        period = float((beats[-1] - beats[0]) / (len(beats) - 1)) * sr / hop
    rms = np.sqrt(np.convolve(y ** 2, np.ones(sr // 4) / (sr // 4), mode="same"))[:: sr // 20]
    rt = np.arange(len(rms)) / 20
    energy = [float(np.interp(b, rt, rms)) for b in beats]
    e = np.array(energy) / (max(energy) + 1e-9) if energy else np.array([])
    # "drop" = point where energy jumps up a lot (good place for a big transition/effect)
    drops = []
    if len(e) > 16:
        sm = np.convolve(e, np.ones(8) / 8, mode="same")
        for k in range(8, len(sm) - 8):
            if sm[k + 4] - sm[k - 4] > 0.35 and (not drops or beats[k] - drops[-1] > 8):
                drops.append(round(float(beats[k]), 2))
    return {"duration": round(dur, 2), "bpm": round(60 * fps / max(period, 1e-6), 1), "beats": [round(float(b), 3) for b in beats],
            "energy": [round(float(x), 3) for x in e], "drops": drops}


# ---------------------------------------------------------------- auto beat-sync edit
def auto_edit(clips_info, music=None, style="energetic", target=None, beats_per_cut="auto", transition="cut",
              motion="auto", aspect="9:16"):
    """clips_info: {file: analysis}. Picks the best segments of every clip and lays them on the beat grid.
    style: energetic (fast cuts) | calm (slow) | cinematic (slow, fades) | reel (fast, punchy)"""
    vids = [(f, a) for f, a in clips_info.items() if a.get("best")]
    if not vids:
        return []
    vids.sort(key=lambda x: -x[1]["score"])
    pool = []  # (file, start, end, quality)
    for f, a in vids:
        for b in a["best"]:
            pool.append([f, b[0], b[1], b[2]])
    # spread: alternate between clips so the same shot doesn't repeat back-to-back
    order, by_file = [], {}
    for it in pool:
        by_file.setdefault(it[0], []).append(it)
    while any(by_file.values()):
        for f in list(by_file):
            if by_file[f]:
                order.append(by_file[f].pop(0))
    base = {"energetic": 2, "reel": 1, "calm": 4, "cinematic": 4}.get(style, 2)
    beats = (music or {}).get("beats") or []
    energy = (music or {}).get("energy") or []
    if target is None:
        target = min(sum(o[2] - o[1] for o in order), (music or {}).get("duration") or 30, 60) if order else 15
    segs, t, k, oi = [], 0.0, 0, 0
    motions = {"energetic": ["punch", "zoom_in", "none", "pan_left"], "reel": ["punch", "shake", "zoom_in", "punch"],
               "calm": ["zoom_in", "pan_right", "zoom_out", "pan_left"], "cinematic": ["zoom_in", "zoom_out", "pan_right", "pan_left"]}.get(style, ["none"])
    while t < target - 0.3 and order:
        if beats:
            k = int(np.searchsorted(beats, t + 0.05))
            n = base if beats_per_cut == "auto" else int(beats_per_cut)
            if beats_per_cut == "auto" and energy and k < len(energy):
                n = max(1, base // 2) if energy[k] > 0.75 else base * 2 if energy[k] < 0.35 else base
            k2 = min(len(beats) - 1, k + n)
            dur = (beats[k2] - t) if k2 > k else 60 / max(1, (music or {}).get("bpm", 120)) * n
        else:
            dur = {"energetic": 1.5, "reel": 1.0, "calm": 3.5, "cinematic": 4.0}.get(style, 2.0)
        dur = max(0.4, min(dur, target - t))
        td = 0.35 if (transition != "cut" and segs) else 0.0
        f, s, e, q = order[oi % len(order)]
        avail = e - s
        if avail < dur:  # stretch the window inside the clip if possible
            cd = clips_info[f]["duration"]
            s = max(0.0, min(s, cd - dur))
            e = min(cd, s + dur)
        dur_src = dur + td  # transitions overlap, so take a little extra to keep cuts on the beat
        if e - s < dur_src:
            cd = clips_info[f]["duration"]
            s = max(0.0, min(s, cd - dur_src)); e = min(cd, s + dur_src)
        seg = {"file": f, "in": round(s, 3), "out": round(min(e, s + dur_src), 3), "speed": 1.0,
               "motion": motions[len(segs) % len(motions)] if motion == "auto" else motion,
               "transition": transition, "trans_dur": 0.35 if transition != "cut" else 0}
        real = seg["out"] - seg["in"]
        if real < dur_src - 0.05:  # clip too short -> slow it down to fill the beat
            seg["speed"] = round(max(0.5, real / dur_src), 3)
        seg["trans_dur"] = td if td else 0
        segs.append(seg)
        t += dur
        oi += 1
    return segs


# ---------------------------------------------------------------- render
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]")
DEVA_RE = re.compile("[\u0900-\u097F]")


def _font(text=""):
    if DEVA_RE.search(text):  # Hindi needs a Devanagari font
        for f in [r"C:\Windows\Fonts\NirmalaB.ttf", r"C:\Windows\Fonts\Nirmala.ttf", r"C:\Windows\Fonts\Nirmala.ttc",
                  r"C:\Windows\Fonts\mangalb.ttf", r"C:\Windows\Fonts\mangal.ttf",
                  "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf", "/usr/share/fonts/opentype/noto/NotoSansDevanagari-Bold.otf",
                  "/System/Library/Fonts/Supplemental/DevanagariMT.ttc", "/System/Library/Fonts/Kohinoor.ttc",
                  "/Library/Fonts/Arial Unicode.ttf"]:
            if os.path.exists(f):
                return f
    for f in [r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\Nirmala.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]:
        if os.path.exists(f):
            return f
    return None


def _esc(p):  # path inside a filter graph
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def seg_len(s):
    return max(0.1, (float(s["out"]) - float(s["in"])) / float(s.get("speed") or 1))


def timeline_times(plan):
    """start time of every segment on the output timeline (transitions overlap)."""
    starts, t = [], 0.0
    segs = plan.get("clips", [])
    for i, s in enumerate(segs):
        starts.append(t)
        d = seg_len(s)
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        ov = float(nxt.get("trans_dur") or 0) if nxt and nxt.get("transition", "cut") != "cut" else 0
        t += d - ov
    return starts, t


def build_command(plan, media_dir, out, preview=False, work=None, paths=None):
    work = work or tempfile.mkdtemp(prefix="ek_")
    P = lambda n: (paths or {}).get(n) or os.path.join(media_dir, n)  # clips can live anywhere on disk
    W, H = ASPECTS.get(plan.get("aspect", "9:16"), ASPECTS["9:16"])
    if preview:
        sc = 540 / min(W, H)
        W, H = int(W * sc) // 2 * 2, int(H * sc) // 2 * 2
    fps = int(plan.get("fps") or 30)
    segs = [s for s in plan.get("clips", []) if os.path.exists(P(s["file"]))]
    if not segs:
        raise ValueError("Timeline khaali hai — pehle clips add karo ya mujhe edit banane ko bolo.")
    music = plan.get("music") or {}
    mfile = P(music["file"]) if music.get("file") else None
    if mfile and not os.path.exists(mfile):
        mfile = None
    keep_audio = bool(music.get("keep_clip_audio")) if mfile else True
    clip_vol = float(music.get("clip_audio_volume", 0.25 if mfile else 1.0))

    args, fc = [FFMPEG, "-y", "-hide_banner", "-v", "error", "-progress", "pipe:1", "-nostats"], []
    starts, total = timeline_times({"clips": segs})
    for i, s in enumerate(segs):
        path = P(s["file"])
        kind = kind_of(path)
        if kind == "image":
            args += ["-loop", "1", "-t", f"{seg_len(s):.3f}", "-i", path]
        else:
            args += ["-ss", f"{float(s['in']):.3f}", "-t", f"{float(s['out']) - float(s['in']):.3f}", "-i", path]
    mi = None
    if mfile:
        mi = len(segs)
        args += ["-ss", f"{float(music.get('start', 0)):.3f}", "-i", mfile]

    for i, s in enumerate(segs):
        d = seg_len(s)
        sp = float(s.get("speed") or 1)
        chain = [f"[{i}:v]setpts=(PTS-STARTPTS)/{sp:.4f}"]
        # cover-fit to the frame (like CapCut "fill"), or fit with blurred background
        if s.get("fit") == "blur" or "blur_bg" in (plan.get("effects") or []):
            chain.append(f"split[a{i}][b{i}];[a{i}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2[bg{i}];"
                         f"[b{i}]scale={W}:{H}:force_original_aspect_ratio=decrease[fg{i}];[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2")
        else:
            chain.append(f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}")
        chain.append(f"fps={fps},setsar=1,format=yuv420p")
        mo = s.get("motion", "none")
        nfr = max(1, int(d * fps))
        if mo in ("zoom_in", "zoom_out", "pan_left", "pan_right", "punch"):
            z = {"zoom_in": f"1+0.12*on/{nfr}", "zoom_out": f"1.12-0.12*on/{nfr}", "pan_left": "1.12", "pan_right": "1.12",
                 "punch": f"1+0.14*max(0,1-on/{max(1, int(fps * 0.3))})"}[mo]
            x = {"pan_left": f"(iw-iw/zoom)*(1-on/{nfr})", "pan_right": f"(iw-iw/zoom)*on/{nfr}"}.get(mo, "iw/2-(iw/zoom/2)")
            chain.append(f"zoompan=z='{z}':x='{x}':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}")
        elif mo == "shake":
            chain.append(f"crop=iw-{W // 30 * 2}:ih-{H // 30 * 2}:x='{W // 30}+{W // 30}*sin(t*47)':y='{H // 30}+{H // 30}*cos(t*39)',scale={W}:{H}")
        if s.get("reverse"):
            chain.append("reverse")
        lk = s.get("look")  # per-clip colour look
        if lk and LOOKS.get(lk):
            chain.append(LOOKS[lk])
        chain.append(f"trim=duration={d:.3f},setpts=PTS-STARTPTS,fps={fps},settb=AVTB")
        fc.append(",".join(chain) + f"[v{i}]")
        # audio per segment
        path = P(s["file"])
        has_a = kind_of(path) == "video" and probe(path)["has_audio"] and keep_audio and not s.get("mute")
        if has_a:
            at = []
            r = sp
            while r > 2.0: at.append("atempo=2.0"); r /= 2
            while r < 0.5: at.append("atempo=0.5"); r /= 0.5
            at.append(f"atempo={r:.4f}")
            fc.append(f"[{i}:a]asetpts=PTS-STARTPTS,{','.join(at)},aresample=48000,aformat=channel_layouts=stereo,"
                      f"volume={clip_vol * float(s.get('volume', 1)):.3f},apad,atrim=duration={d:.3f}[a{i}]")
        else:
            fc.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f}[a{i}]")

    # transitions
    cur_v, cur_a, acc = "v0", "a0", seg_len(segs[0])
    for i in range(1, len(segs)):
        s = segs[i]
        tr = s.get("transition", "cut")
        td = float(s.get("trans_dur") or 0.35)
        d = seg_len(s)
        if tr != "cut" and tr in TRANSITIONS:
            td = max(0.1, min(td, d * 0.45, seg_len(segs[i - 1]) * 0.45))
            off = acc - td
            fc.append(f"[{cur_v}][v{i}]xfade=transition={tr}:duration={td:.3f}:offset={off:.3f}[x{i}]")
            fc.append(f"[{cur_a}][a{i}]acrossfade=d={td:.3f}[y{i}]")
            acc = acc + d - td
        else:
            fc.append(f"[{cur_v}][{cur_a}][v{i}][a{i}]concat=n=2:v=1:a=1[x{i}][y{i}]")
            acc += d
        cur_v, cur_a = f"x{i}", f"y{i}"
    total = acc

    # global colour + effects
    post = []
    col = plan.get("color") or {}
    if col.get("lut"):
        lp = P(col["lut"])
        if os.path.exists(lp):
            post.append(f"lut3d=file='{_esc(lp)}'")
    look = LOOKS.get(col.get("preset", "none"), "")
    if look:
        post.append(look)
    adj = []
    if col.get("brightness"): adj.append(f"brightness={float(col['brightness']):.3f}")
    if col.get("contrast") not in (None, 1, 1.0): adj.append(f"contrast={float(col['contrast']):.3f}")
    if col.get("saturation") not in (None, 1, 1.0): adj.append(f"saturation={float(col['saturation']):.3f}")
    if col.get("gamma") not in (None, 1, 1.0): adj.append(f"gamma={float(col['gamma']):.3f}")
    if adj: post.append("eq=" + ":".join(adj))
    if col.get("temperature"):  # -1 cool .. +1 warm
        tv = float(col["temperature"]) * 0.12
        post.append(f"colorbalance=rm={tv:.3f}:bm={-tv:.3f}")
    fx = plan.get("effects") or []
    if "sharpen" in fx: post.append("unsharp=5:5:0.8")
    if "glow" in fx: post.append("split[g1][g2];[g2]gblur=sigma=12,eq=brightness=0.05[g3];[g1][g3]blend=all_mode=screen:all_opacity=0.35")
    if "vignette" in fx: post.append("vignette=PI/4.5")
    if "grain" in fx: post.append("noise=alls=10:allf=t")
    if "letterbox" in fx:
        bh = int(H * 0.11) if W > H else int(H * 0.06)
        post.append(f"drawbox=x=0:y=0:w=iw:h={bh}:color=black:t=fill,drawbox=x=0:y=ih-{bh}:w=iw:h={bh}:color=black:t=fill")
    if "beat_flash" in fx and music.get("beats_used"):
        bts = [b for b in music["beats_used"] if b < total][:150]
        if bts:
            expr = "+".join(f"between(t,{b:.2f},{b + 0.06:.2f})" for b in bts)
            post.append(f"eq=brightness=0.22:enable='{expr}'")
    fi, fo = float(plan.get("fade_in") or 0), float(plan.get("fade_out") or 0)
    if fi: post.append(f"fade=t=in:st=0:d={fi:.2f}")
    if fo: post.append(f"fade=t=out:st={max(0, total - fo):.2f}:d={fo:.2f}")

    # text / titles
    for k, tx in enumerate(plan.get("texts") or []):
        text = EMOJI_RE.sub("", str(tx.get("text", ""))).strip()  # ffmpeg can't draw colour emoji
        font = _font(text)
        if not font or not text:
            continue
        # wrap long lines so they fit the frame
        maxc = 16 if H > W else 30
        words, lines, cur = text.split(), [], ""
        for w_ in words:
            if cur and len(cur) + 1 + len(w_) > maxc:
                lines.append(cur); cur = w_
            else:
                cur = (cur + " " + w_).strip()
        if cur: lines.append(cur)
        text = "\n".join(lines[:4])
        longest = max(len(l) for l in lines[:4])
        tf = os.path.join(work, f"t{k}.txt")
        with open(tf, "w", encoding="utf-8") as fh:
            fh.write(text)
        a, b = float(tx.get("start", 0)), float(tx.get("end", min(total, float(tx.get("start", 0)) + 3)))
        size = max(14, int(float(tx.get("size", 72)) * min(W, H) / 1080))
        size = int(min(size, 0.9 * W / (0.58 * max(1, longest))))
        pos = tx.get("pos", "center")
        y = {"top": "h*0.12", "bottom": "h*0.80-text_h", "center": "(h-text_h)/2"}.get(pos, "(h-text_h)/2")
        anim = tx.get("anim", "fade")
        alpha = f"if(lt(t,{a}+0.3),(t-{a})/0.3,if(gt(t,{b}-0.3),({b}-t)/0.3,1))" if anim != "none" else "1"
        if anim == "slide_up":
            y = f"({y})+40*max(0,1-(t-{a})/0.35)"
        color = tx.get("color", "white")
        box = ":box=1:boxcolor=black@0.45:boxborderw=18" if tx.get("box") else ""
        fsz = str(size)
        if anim == "pop":
            fsz = f"{size}*min(1,0.6+(t-{a})*2)"
        post.append(f"drawtext=fontfile='{_esc(font)}':textfile='{_esc(tf)}':fontsize='{fsz}':fontcolor={color}"
                    f":line_spacing=8:x=(w-text_w)/2:y='{y}':alpha='{alpha}':borderw=3:bordercolor=black@0.7{box}"
                    f":enable='between(t,{a:.2f},{b:.2f})'")
    fc.append(f"[{cur_v}]" + (",".join(post) if post else "null") + ",format=yuv420p[vout]")

    # audio mix
    if mi is not None:
        mv = float(music.get("volume", 1.0))
        fc.append(f"[{mi}:a]aresample=48000,aformat=channel_layouts=stereo,volume={mv:.3f},atrim=duration={total:.3f},"
                  f"afade=t=out:st={max(0, total - 1.5):.2f}:d=1.5[mus]")
        fc.append(f"[{cur_a}][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
    else:
        fc.append(f"[{cur_a}]anull[aout]")

    script = os.path.join(work, "graph.txt")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(";\n".join(fc))
    fc_opt = ["-/filter_complex", script] if ffmpeg_major() >= 7 else ["-filter_complex_script", script]
    args += fc_opt + ["-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}",
             "-c:v", "libx264", "-preset", "ultrafast" if preview else "veryfast", "-crf", "28" if preview else "20",
             "-c:a", "aac", "-b:a", "128k" if preview else "192k", "-movflags", "+faststart", out]
    return args, total


def render(plan, media_dir, out, preview=False, on_progress=None, paths=None):
    work = tempfile.mkdtemp(prefix="ek_")
    try:
        cmd, total = build_command(plan, media_dir, out, preview, work, paths)
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        err = []
        threading.Thread(target=lambda: err.extend(p.stderr.read().decode("utf-8", "ignore").splitlines()), daemon=True).start()
        for line in p.stdout:
            line = line.decode("utf-8", "ignore").strip()
            if line.startswith("out_time_us=") and on_progress:
                try:
                    on_progress(min(0.99, int(line.split("=")[1]) / 1e6 / max(0.1, total)))
                except ValueError:
                    pass
        p.wait()
        if p.returncode != 0:
            raise RuntimeError("ffmpeg error: " + " | ".join(err[-6:]))
        if on_progress:
            on_progress(1.0)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":  # quick CLI: python engine.py analyze file.mp4 | beats song.mp3
    if len(sys.argv) >= 3 and sys.argv[1] == "analyze":
        a = analyze_clip(sys.argv[2]); a.pop("per_sec"); print(json.dumps(a, indent=1))
    elif len(sys.argv) >= 3 and sys.argv[1] == "beats":
        m = analyze_music(sys.argv[2]); print(m["bpm"], len(m["beats"]), m["beats"][:12], m["drops"])
