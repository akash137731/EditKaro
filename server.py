"""EditKaro local server — run `python server.py`, then open http://localhost:8765
Only Python standard library + numpy + ffmpeg. Nothing is uploaded anywhere
(except your text instruction + clip info to Gemini, if you add a key)."""
import json, mimetypes, os, queue, re, shutil, subprocess, sys, threading, time, traceback, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine, brain  # noqa: E402

PORT = int(os.environ.get("EDITKARO_PORT", 8765))
PROJ = os.path.join(HERE, "project")
MEDIA, THUMBS, OUT = (os.path.join(PROJ, d) for d in ("media", "thumbs", "out"))
CFG = os.path.join(HERE, "config.json")
STATE_F = os.path.join(PROJ, "state.json")
for d in (MEDIA, THUMBS, OUT):
    os.makedirs(d, exist_ok=True)

EMPTY_PLAN = {"aspect": "9:16", "fps": 30, "clips": [], "music": {}, "color": {"preset": "none"}, "effects": [], "texts": [],
              "fade_in": 0, "fade_out": 0}
lock = threading.RLock()
state = {"media": {}, "plan": json.loads(json.dumps(EMPTY_PLAN)), "history": [], "undo": [], "job": None, "reference": None, "reviewing": False}
if os.path.exists(STATE_F):
    try:
        state.update(json.load(open(STATE_F, encoding="utf-8")))
        state["job"] = None
    except ValueError:
        pass
cfg = {"api_key": "", "model": ""}
if os.path.exists(CFG):
    try:
        cfg.update(json.load(open(CFG, encoding="utf-8")))
    except ValueError:
        pass


def mpath(name):
    m = state["media"].get(name) or {}
    return m.get("path") or os.path.join(MEDIA, name)


def all_paths():
    return {n: mpath(n) for n in state["media"]}


MEDIA_EXT = engine.VIDEO_EXT | engine.AUDIO_EXT | engine.IMAGE_EXT | {".cube"}


def register(path):
    """Add a file from anywhere on the PC WITHOUT copying it (no upload needed)."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    if ext not in MEDIA_EXT or not os.path.isfile(path):
        return None
    with lock:
        for n, m in state["media"].items():
            if os.path.normcase(m.get("path") or "") == os.path.normcase(path):
                return n
        base = re.sub(r"[^\w.\-]", "_", os.path.basename(path), flags=re.U)
        name, k = base, 1
        while name in state["media"]:
            k += 1
            b, e = os.path.splitext(base)
            name = f"{b}_{k}{e}"
        kind = "lut" if ext == ".cube" else engine.kind_of(path)
        state["media"][name] = {"kind": kind, "status": "ready" if kind == "lut" else "analyzing", "analysis": None,
                                "path": path, "linked": True}
    if kind != "lut":
        work_q.put(name)
    return name


PICKER = r"""
import sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update()
mode = sys.argv[1]
vid = '*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.3gp *.mts *.MP4 *.MOV'
if mode == 'folder':
    print(filedialog.askdirectory(title='EditKaro - clips wala folder chuno', parent=r) or '')
elif mode == 'files':
    print('\n'.join(filedialog.askopenfilenames(title='EditKaro - clips / gaana / photo chuno', parent=r,
        filetypes=[('Video, gaana, photo', vid + ' *.mp3 *.wav *.m4a *.aac *.ogg *.flac *.jpg *.jpeg *.png *.webp *.cube'), ('Sab files', '*.*')])))
else:
    print(filedialog.askopenfilename(title='EditKaro - reference clip chuno', parent=r, filetypes=[('Video', vid), ('Sab files', '*.*')]) or '')
"""


def pick_mac(mode):
    """macOS: native Finder dialog via AppleScript (no tkinter needed)."""
    if mode == "folder":
        scr = 'POSIX path of (choose folder with prompt "EditKaro - clips wala folder chuno")'
    elif mode == "files":
        scr = ('set fs to choose file with prompt "EditKaro - clips / gaana / photo chuno" with multiple selections allowed\n'
               'set out to ""\nrepeat with f in fs\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out')
    else:
        scr = 'POSIX path of (choose file with prompt "EditKaro - reference clip chuno")'
    r = subprocess.run(["osascript", "-e", 'tell application "System Events" to activate', "-e", scr],
                       capture_output=True, timeout=600)
    return [l.strip() for l in r.stdout.decode("utf-8", "ignore").splitlines() if l.strip()]


def pick(mode):
    if sys.platform == "darwin":
        return pick_mac(mode)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", PICKER, mode], capture_output=True, env=env, timeout=600,
                       creationflags=engine.NOWIN)
    return [l.strip() for l in r.stdout.decode("utf-8", "ignore").splitlines() if l.strip()]


def scan_folder(folder, max_files=200):
    out = []
    for root, dirs, files in os.walk(folder):
        if root[len(folder):].count(os.sep) >= 2:
            dirs[:] = []
        for f in sorted(files):
            if os.path.splitext(f)[1].lower() in MEDIA_EXT:
                out.append(os.path.join(root, f))
        if len(out) >= max_files:
            break
    return out[:max_files]


def save():
    with lock:
        s = {k: v for k, v in state.items() if k != "job"}
        s["undo"] = s["undo"][-30:]
        s["history"] = s["history"][-60:]
        tmp = STATE_F + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False)
        os.replace(tmp, STATE_F)


# ------------------------------------------------------------ background analysis
work_q = queue.Queue()


def analyzer():
    while True:
        name = work_q.get()
        if name.startswith("__vision__:"):
            vision_job(name.split(":", 1)[1])
            continue
        if name == "__reference__":
            ref = state.get("reference") or {}
            try:
                a = engine.analyze_reference(ref["path"])
                engine.thumbnail(ref["path"], os.path.join(THUMBS, "__reference__.jpg"))
                song = None
                if a.get("has_audio"):  # the reference's own song becomes usable as music
                    song = engine.analyze_music(ref["path"])
                with lock:
                    if state.get("reference"):
                        state["reference"].update(analysis=a, status="ready")
                    for n in [n for n, m in state["media"].items() if m.get("ref_song")]:
                        state["media"].pop(n)
                    if song and song.get("beats"):
                        state["media"]["reference_song"] = {"kind": "audio", "status": "ready", "analysis": song,
                                                            "path": ref["path"], "ref_song": True}
            except Exception as e:
                traceback.print_exc()
                with lock:
                    if state.get("reference"):
                        state["reference"]["status"] = "error: " + str(e)[:80]
            save()
            continue
        path = mpath(name)
        try:
            kind = engine.kind_of(path)
            if kind == "video":
                engine.thumbnail(path, os.path.join(THUMBS, name + ".jpg"))
                a = engine.analyze_clip(path)
                a.pop("per_sec", None)
            elif kind == "audio":
                a = engine.analyze_music(path)
            elif kind == "image":
                engine.thumbnail(path, os.path.join(THUMBS, name + ".jpg"), 0)
                a = {"duration": 5.0, "score": 7, "best": [[0, 5, 7]], "summary": "photo"}
            else:
                a = {}
            with lock:
                if name in state["media"]:
                    state["media"][name]["analysis"] = a
                    state["media"][name]["status"] = "ready"
            if kind == "video" and cfg.get("api_key"):
                work_q.put("__vision__:" + name)
        except Exception as e:  # keep the worker alive
            traceback.print_exc()
            with lock:
                if name in state["media"]:
                    state["media"][name]["status"] = "error: " + str(e)[:80]
        save()


threading.Thread(target=analyzer, daemon=True).start()
for n, m in state["media"].items():
    if m.get("status") != "ready":
        work_q.put(n)
if state.get("reference") and state["reference"].get("status") != "ready":
    work_q.put("__reference__")
if cfg.get("api_key"):
    for n, m in state["media"].items():
        if m["kind"] == "video" and m.get("analysis") and not (m["analysis"].get("ai") or {}).get("summary"):
            work_q.put("__vision__:" + n)


def vision_job(name):
    """AI ki aankhein: Gemini looks at ~8 frames of the clip and says what happens + best moments."""
    with lock:
        m = state["media"].get(name)
        if not m or not m.get("analysis") or (m["analysis"].get("ai") or {}).get("summary"):
            return
        dur = m["analysis"].get("duration") or 0
        m["vision"] = "dekh raha hoon"
    try:
        frames = engine.keyframes(mpath(name), engine.sample_times(dur, 8))
        ai = brain.vision_describe(frames, cfg["api_key"], cfg.get("model") or None, name)
        ai = ai if isinstance(ai, dict) else {}
        ai["moments"] = [x for x in (ai.get("moments") or []) if isinstance(x, dict) and "t" in x][:12]
        with lock:
            if name in state["media"]:
                state["media"][name]["analysis"]["ai"] = ai
                state["media"][name]["vision"] = "ready"
    except Exception as e:
        traceback.print_exc()
        with lock:
            if name in state["media"]:
                state["media"][name]["vision"] = "error: " + str(e)[:100]
    save()


def ai_infos():
    """Clip analyses where the AI's best moments come first (so auto/reference edits cut around them)."""
    infos = {}
    for n, m in state["media"].items():
        if m["kind"] not in ("video", "image") or not m.get("analysis"):
            continue
        a = json.loads(json.dumps(m["analysis"]))
        ai = a.get("ai") or {}
        d = a.get("duration") or 0
        mom = sorted((x for x in ai.get("moments") or [] if float(x.get("score", 0)) >= 6), key=lambda x: -float(x.get("score", 0)))
        if mom:
            wins = [[max(0.0, float(x["t"]) - 0.6), min(d, float(x["t"]) + 2.4), float(x.get("score", 7))] for x in mom]
            a["best"] = wins + [b for b in a.get("best") or [] if all(abs(b[0] - w[0]) > 1.2 for w in wins)]
            a["score"] = round((a.get("score", 6) + float(mom[0].get("score", 7))) / 2, 1)
        infos[n] = a
    return infos


def safe_name(n):
    n = os.path.basename(n).strip().replace(" ", "_")
    n = re.sub(r"[^\w.\-]", "", n, flags=re.U) or "file"
    base, ext = os.path.splitext(n)
    k, out = 1, n
    while os.path.exists(os.path.join(MEDIA, out)):
        k += 1
        out = f"{base}_{k}{ext}"
    return out


def apply_result(res):
    """Take the brain's answer and update the plan (auto edit -> engine builds clips)."""
    with lock:
        plan = state["plan"]
        new = res.get("plan")
        changed = False
        if isinstance(new, dict):
            state["undo"].append(json.loads(json.dumps(plan)))
            plan = brain.validate(new, state["media"])
            changed = True
        auto = res.get("auto")
        if isinstance(auto, dict):
            if not changed:
                state["undo"].append(json.loads(json.dumps(plan)))
            infos = ai_infos()
            mus = None
            if plan.get("music", {}).get("file"):
                mus = (state["media"].get(plan["music"]["file"]) or {}).get("analysis")
            target = auto.get("target")
            ref = (state.get("reference") or {}).get("analysis")
            if auto.get("style") == "reference" and ref and not ref.get("error"):
                for n, a in infos.items():  # clips analysed by an older version have no colour data yet
                    if not a.get("color") and a.get("best"):
                        st = float(a["best"][0][0])
                        a["color"] = engine.color_stats(mpath(n), fps=2, start=st, dur=3)
                        with lock:
                            if state["media"].get(n, {}).get("analysis"):
                                state["media"][n]["analysis"]["color"] = a["color"]
                plan["aspect"] = ref.get("aspect", plan.get("aspect"))
                plan["clips"] = engine.reference_edit(infos, ref, mus, float(target) if target else None)
                plan["color"] = engine.match_color(ref.get("color"), [a.get("color") for a in infos.values()])
                if ref.get("avg_shot", 2) < 1.2 and "beat_flash" not in plan.get("effects", []) and mus:
                    plan.setdefault("effects", []).append("beat_flash")
                plan = brain.validate(plan, state["media"])
                if mus:
                    plan["music"]["beats_used"] = [b - float(plan["music"].get("start", 0)) for b in mus.get("beats", [])
                                                   if b >= float(plan["music"].get("start", 0))]
                state["plan"] = plan
                return True
            segs = engine.auto_edit(infos, mus, style=auto.get("style", "energetic"),
                                    target=float(target) if target else None,
                                    beats_per_cut=auto.get("beats_per_cut", "auto"),
                                    transition=auto.get("transition", "cut") if auto.get("transition") in engine.TRANSITIONS else "cut",
                                    motion=auto.get("motion", "auto"), aspect=plan.get("aspect", "9:16"))
            plan["clips"] = segs
            if mus:
                plan["music"]["beats_used"] = [b - float(plan["music"].get("start", 0)) for b in mus.get("beats", [])
                                               if b >= float(plan["music"].get("start", 0))]
            plan = brain.validate(plan, state["media"])
            if mus:
                plan["music"]["beats_used"] = [b - float(plan["music"].get("start", 0)) for b in mus.get("beats", [])
                                               if b >= float(plan["music"].get("start", 0))]
            changed = True
        elif changed and plan.get("music", {}).get("file"):
            mus = (state["media"].get(plan["music"]["file"]) or {}).get("analysis") or {}
            plan["music"]["beats_used"] = [b - float(plan["music"].get("start", 0)) for b in mus.get("beats", [])
                                           if b >= float(plan["music"].get("start", 0))]
        state["plan"] = plan
        return changed


def review_job(request, rounds_left):
    """Khud check karna: free rule checks + Gemini looks at the preview and fixes what's wrong (max 1 extra render)."""
    with lock:
        plan = json.loads(json.dumps(state["plan"]))
        media = json.loads(json.dumps(state["media"]))
        state["reviewing"] = True
    try:
        msgs = []
        plan2, notes = engine.qa_fix(json.loads(json.dumps(plan)), ai_infos())
        fixed = plan2 if plan2["clips"] != plan["clips"] else None
        if notes:
            msgs.append("🔧 Check: " + "; ".join(notes))
        if cfg.get("api_key"):
            starts, total = engine.timeline_times(plan)
            mids = [st + engine.seg_len(c) / 2 for st, c in zip(starts, plan["clips"])][:14]
            if len(mids) > 10:
                mids = mids[:: max(1, len(mids) // 10)][:10]
            frames = engine.keyframes(os.path.join(OUT, "preview.mp4"), mids, width=320)
            rv = brain.review_preview(frames, plan, request, media, cfg["api_key"], cfg.get("model") or None)
            if isinstance(rv, dict):
                iss = [str(x) for x in rv.get("issues") or []][:5]
                msgs.append(f"🔍 Maine preview dekha — score {rv.get('score', '?')}/10" + (":\n• " + "\n• ".join(iss) if iss else ". Sab theek laga ✅"))
                if isinstance(rv.get("fixed_plan"), dict) and float(rv.get("score") or 10) < 8 and rounds_left > 0:
                    fp = brain.validate(rv["fixed_plan"], state["media"])
                    if fp.get("clips"):
                        fp["music"] = fp.get("music") or plan.get("music") or {}
                        if plan.get("music", {}).get("beats_used") and fp["music"].get("file") == plan["music"].get("file"):
                            fp["music"]["beats_used"] = plan["music"]["beats_used"]
                        fixed = fp
        if fixed is not None and rounds_left > 0:
            with lock:
                state["undo"].append(plan)
                state["plan"] = fixed
            msgs.append("✨ Galtiyan theek karke naya preview bana raha hoon…")
        with lock:
            if msgs:
                state["history"].append({"role": "ai", "text": "\n".join(msgs), "model": "review"})
        save()
        if fixed is not None and rounds_left > 0:
            start_render("preview", review=None)
    except Exception as e:
        traceback.print_exc()
        with lock:
            state["history"].append({"role": "ai", "text": f"(review nahi ho paya: {str(e)[:120]})", "model": "review"})
    finally:
        with lock:
            state["reviewing"] = False


def start_render(quality, review=None):
    with lock:
        if state["job"] and state["job"]["status"] == "running":
            return False, "Pehle wala render chal raha hai"
        plan = json.loads(json.dumps(state["plan"]))
        name = f"{'preview' if quality == 'preview' else 'EditKaro_' + time.strftime('%Y%m%d_%H%M%S')}.mp4"
        job = {"status": "running", "progress": 0.0, "quality": quality, "file": name, "error": None, "started": time.time()}
        state["job"] = job

    def go():
        try:
            engine.render(plan, MEDIA, os.path.join(OUT, name), preview=quality == "preview",
                          on_progress=lambda p: job.__setitem__("progress", round(p, 3)), paths=all_paths())
            job["status"] = "done"
        except Exception as e:
            traceback.print_exc()
            job["status"], job["error"] = "error", str(e)[:600]
        job["took"] = round(time.time() - job["started"], 1)
        if review and job["status"] == "done":
            review_job(review, rounds_left=1)

    threading.Thread(target=go, daemon=True).start()
    return True, name


# ------------------------------------------------------------ http
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _file(self, path):
        if not os.path.isfile(path):
            return self._json({"error": "not found"}, 404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1): start = int(m.group(1))
                if m.group(2): end = min(size - 1, int(m.group(2)))
                if not m.group(1) and m.group(2): start, end = size - int(m.group(2)), size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.unquote(u.path)
        if p in ("/", "/index.html"):
            return self._file(os.path.join(HERE, "ui", "index.html"))
        if p.startswith("/media/"):
            return self._file(mpath(os.path.basename(p[len("/media/"):])))
        if p == "/reference":
            return self._file((state.get("reference") or {}).get("path", ""))
        for pre, d in (("/thumbs/", THUMBS), ("/out/", OUT)):
            if p.startswith(pre):
                return self._file(os.path.join(d, os.path.basename(p[len(pre):])))
        if p == "/api/state":
            with lock:
                st = {k: v for k, v in state.items() if k != "undo"}
                st["undo_count"] = len(state["undo"])
                st["reviewing"] = bool(state.get("reviewing"))
                st["has_key"] = bool(cfg.get("api_key"))
                st["model"] = cfg.get("model") or ""
                st["timeline"] = engine.timeline_times(state["plan"]) if state["plan"].get("clips") else ([], 0)
                st["looks"], st["transitions"], st["motions"], st["effects"] = list(engine.LOOKS), engine.TRANSITIONS, engine.MOTIONS, engine.EFFECTS
                st["outputs"] = sorted([f for f in os.listdir(OUT) if f.startswith("EditKaro_")], reverse=True)[:10]
            return self._json(st)
        if p == "/api/job":
            return self._json(state["job"] or {})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        p, qs = u.path, urllib.parse.parse_qs(u.query)
        try:
            if p == "/api/upload":
                name = safe_name(qs.get("name", ["clip.mp4"])[0])
                n = int(self.headers.get("Content-Length") or 0)
                with open(os.path.join(MEDIA, name), "wb") as f:
                    left = n
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                kind = engine.kind_of(name) if not name.lower().endswith(".cube") else "lut"
                with lock:
                    state["media"][name] = {"kind": kind, "status": "analyzing" if kind != "lut" else "ready", "analysis": None,
                                            "path": os.path.join(MEDIA, name)}
                if kind != "lut":
                    work_q.put(name)
                save()
                return self._json({"ok": True, "name": name})
            if p == "/api/chat":
                msg = (self._body().get("msg") or "").strip()
                if not msg:
                    return self._json({"error": "khaali message"}, 400)
                with lock:
                    plan = json.loads(json.dumps(state["plan"]))
                    media = json.loads(json.dumps(state["media"]))
                    hist = state["history"][-6:]
                busy = [n for n, m in media.items() if m.get("status") == "analyzing"]
                ref = (state.get("reference") or {}).get("analysis")
                res = brain.think(msg, plan, media, cfg.get("api_key"), cfg.get("model") or None, hist, ref)
                changed = apply_result(res)
                reply = res.get("reply") or ("Ho gaya" if changed else "Samajh nahi aaya")
                if busy:
                    reply += f"\n(⏳ {len(busy)} file abhi analyze ho rahi hai — ho jaane ke baad dobara bolo to aur achha edit banega)"
                auto_prev = changed and bool(state["plan"].get("clips"))
                if auto_prev:
                    reply = reply.replace("▶ Preview dabao.", "Preview ban raha hai ⏳").replace("▶ Preview dabao", "Preview ban raha hai ⏳")
                with lock:
                    state["history"] += [{"role": "user", "text": msg}, {"role": "ai", "text": reply, "model": res.get("model")}]
                save()
                if auto_prev:
                    start_render("preview", review=msg)
                return self._json({"reply": reply, "changed": changed, "preview": auto_prev})
            if p == "/api/render":
                ok, info = start_render(self._body().get("quality", "preview"))
                return self._json({"ok": ok, "info": info}, 200 if ok else 409)
            if p == "/api/plan":  # manual edits from the UI
                b = self._body()
                with lock:
                    state["undo"].append(json.loads(json.dumps(state["plan"])))
                    state["plan"] = brain.validate(b.get("plan") or {}, state["media"])
                save()
                return self._json({"ok": True})
            if p == "/api/undo":
                with lock:
                    if state["undo"]:
                        state["plan"] = state["undo"].pop()
                save()
                return self._json({"ok": True})
            if p == "/api/delete":
                name = os.path.basename(self._body().get("name", ""))
                with lock:
                    state["media"].pop(name, None)
                    state["plan"]["clips"] = [c for c in state["plan"]["clips"] if c["file"] != name]
                for fp in [os.path.join(MEDIA, name), os.path.join(THUMBS, name + ".jpg")]:
                    try:
                        os.remove(fp)  # only our own copies; linked originals on the PC are never touched
                    except OSError:
                        pass
                save()
                return self._json({"ok": True})
            if p == "/api/new":
                with lock:
                    state.update({"media": {}, "plan": json.loads(json.dumps(EMPTY_PLAN)), "history": [], "undo": [], "job": None, "reference": None})
                for d in (MEDIA, THUMBS, OUT):
                    for f in os.listdir(d):
                        if not f.startswith("EditKaro_"):
                            try:
                                os.remove(os.path.join(d, f))
                            except OSError:
                                pass
                save()
                return self._json({"ok": True})
            if p == "/api/pick":
                mode = self._body().get("mode", "files")
                paths = pick("folder" if mode == "folder" else "reference" if mode == "reference" else "files")
                if mode == "folder":
                    paths = scan_folder(paths[0]) if paths else []
                if mode == "reference":
                    if not paths:
                        return self._json({"ok": False, "added": []})
                    with lock:
                        state["reference"] = {"path": paths[0], "name": os.path.basename(paths[0]), "status": "analyzing", "analysis": None}
                    work_q.put("__reference__")
                    save()
                    return self._json({"ok": True, "added": [paths[0]]})
                added = [n for n in (register(x) for x in paths) if n]
                save()
                return self._json({"ok": True, "added": added})
            if p == "/api/set_reference":  # turn one of the added clips into the reference
                name = self._body().get("name", "")
                with lock:
                    m = state["media"].pop(name, None)
                    if m:
                        state["reference"] = {"path": m.get("path") or os.path.join(MEDIA, name), "name": name, "status": "analyzing", "analysis": None}
                        state["plan"]["clips"] = [c for c in state["plan"]["clips"] if c["file"] != name]
                if m:
                    work_q.put("__reference__")
                save()
                return self._json({"ok": bool(m)})
            if p == "/api/clear_reference":
                with lock:
                    state["reference"] = None
                save()
                return self._json({"ok": True})
            if p == "/api/settings":
                b = self._body()
                if "api_key" in b:
                    cfg["api_key"] = (b["api_key"] or "").strip()
                if "model" in b:
                    cfg["model"] = (b["model"] or "").strip()
                with open(CFG, "w", encoding="utf-8") as f:
                    json.dump(cfg, f)
                if cfg.get("api_key"):
                    for n, m in list(state["media"].items()):
                        if m["kind"] == "video" and m.get("analysis") and not (m["analysis"].get("ai") or {}).get("summary"):
                            work_q.put("__vision__:" + n)
                return self._json({"ok": True, "has_key": bool(cfg["api_key"])})
            if p == "/api/open_out":
                if os.name == "nt":
                    os.startfile(OUT)  # noqa
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", OUT])
                return self._json({"ok": True, "path": OUT})
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": str(e)[:400]}, 500)
        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    if not shutil.which("ffmpeg"):
        print("\n!! ffmpeg nahi mila. start.bat chalao ya https://www.gyan.dev/ffmpeg/builds/ se install karo.\n")
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://localhost:{PORT}"
    print(f"\n  EditKaro chal raha hai: {url}\n  Band karne ke liye ye window close karo.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
