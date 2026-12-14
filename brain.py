"""EditKaro brain: turns a Hinglish instruction into an edit plan.

1. Gemini (Google AI Studio free API key) — understands anything you type.
2. Offline fallback — keyword rules, so the app still works with no key / no internet.
No Claude credits are used anywhere.
"""
import base64, copy, json, re, socket, urllib.error, urllib.request

import engine

MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-flash-latest"]  # fast free models first

SCHEMA_DOC = """
PLAN (JSON) — the whole edit. Times are seconds.
{
 "aspect": "9:16" | "16:9" | "1:1" | "4:5",
 "fps": 30,
 "clips": [  // the timeline, in order
   {"file": "<media file name>", "in": 0.0, "out": 3.2,   // part of the source clip to use
    "speed": 1.0,            // 0.25..4 (0.5 = slow motion, 2 = fast)
    "motion": "none|zoom_in|zoom_out|pan_left|pan_right|punch|shake",   // punch = quick zoom hit on the beat
    "transition": "cut|fade|fadeblack|fadewhite|dissolve|wipeleft|wiperight|wipeup|wipedown|slideleft|slideright|slideup|slidedown|smoothleft|smoothright|circleopen|circleclose|radial|pixelize|zoomin|hblur|squeezeh|squeezev|diagtl|horzopen|vertopen",  // transition INTO this clip
    "trans_dur": 0.4, "reverse": false, "mute": false, "volume": 1.0,
    "look": "<optional per-clip colour look>", "fit": "fill|blur"}
 ],
 "music": {"file": "<audio file>", "start": 0, "volume": 1.0, "keep_clip_audio": false, "clip_audio_volume": 0.25},
 "color": {"preset": "none|cinematic|teal_orange|warm|cool|vintage|bw|vivid|moody|bright|film|pastel|neon|wedding",
           "brightness": 0, "contrast": 1, "saturation": 1, "gamma": 1, "temperature": 0,   // temperature -1 cool .. +1 warm
           "lut": "<optional .cube file from media>"},
 "effects": ["vignette","grain","letterbox","beat_flash","glow","sharpen","blur_bg"],
 "texts": [{"text": "...", "start": 0, "end": 3, "pos": "top|center|bottom", "size": 72, "color": "white|yellow|#ff0066",
            "anim": "none|fade|slide_up|pop", "box": false}],
 "fade_in": 0, "fade_out": 0
}
REFERENCE — if REFERENCE_CLIP is given and the user wants it "reference jaisa / waisa / same style", return
"auto": {"style": "reference"} (the engine copies its cut rhythm, transitions, colour and size). You may still add texts/effects in plan.
AUTO EDIT — instead of writing clips yourself you may ask the engine to build a beat-synced timeline
from the best parts of every clip: "auto": {"style": "energetic|reel|calm|cinematic", "target": <seconds or null>,
"beats_per_cut": "auto|1|2|4", "transition": "cut|fade|...", "motion": "auto|none|punch|..."}
"""

SYSTEM = """You are EditKaro, a video editor assistant inside a free desktop app (like CapCut + Premiere + After Effects + DaVinci).
The user speaks Hinglish (Hindi in Latin script mixed with English). Reply in short friendly Hinglish.
You edit by returning JSON only:
{"reply": "<1-3 short Hinglish sentences: what you did / suggestion>",
 "plan": <the FULL updated PLAN, or null if nothing should change>,
 "auto": <AUTO EDIT object or null>}
Rules:
- Keep everything from the current plan the user did not ask to change.
- Use only files that exist in MEDIA. Never invent file names. Respect clip durations (out <= duration).
- Use the clip ANALYSIS (score, best segments, notes) to choose good shots: prefer high score, skip dark/blurry/shaky parts.
- "seen" = what the AI actually saw in the clip (summary, tags, moments with times + scores, story_role). Use it like a real
  editor: build a story (opening hook -> build_up -> highlight/emotional peak on the music drop -> closing), cut around the
  best moments (put "in" ~0.5s before a moment), never use moments listed as problems.
- If MUSIC beats exist and the user wants beat sync / song ke hisab se, use "auto" (it cuts exactly on beats) or align
  clip lengths to multiples of the beat interval yourself.
- For "analyze / kaunsi clip achhi hai" questions, answer in reply using the analysis and set plan to null.
- Reels/shorts/Instagram => aspect 9:16. YouTube => 16:9.
- Text overlays: no emoji inside text (they don't render); Hindi in Devanagari is ok.
""" + SCHEMA_DOC


def _media_summary(media):
    out = []
    for name, m in media.items():
        a = m.get("analysis") or {}
        if m["kind"] == "video":
            d = {"file": name, "type": "video", "duration": a.get("duration"), "score_10": a.get("score"),
                 "best_segments": a.get("best"), "notes": a.get("summary"), "energy": a.get("energy"),
                 "size": f"{a.get('width')}x{a.get('height')}"}
            ai = a.get("ai") or {}
            if ai.get("summary"):  # what Gemini SAW in the clip
                d["seen"] = {k: ai.get(k) for k in ("summary", "tags", "shot", "moments", "problems", "story_role")}
            out.append(d)
        elif m["kind"] == "audio":
            out.append({"file": name, "type": "music", "duration": a.get("duration"), "bpm": a.get("bpm"),
                        "beats_count": len(a.get("beats") or []), "first_beats": (a.get("beats") or [])[:8], "drops": a.get("drops")})
        elif m["kind"] == "image":
            out.append({"file": name, "type": "image"})
        elif name.lower().endswith(".cube"):
            out.append({"file": name, "type": "lut"})
    return out


def _extract_json(txt):
    txt = txt.strip()
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0) if m else txt)


class ApiError(Exception):
    def __init__(self, code, detail):
        super().__init__(f"{code} {detail}")
        self.code, self.detail = code, detail


def _ssl_ctx():
    """python.org Python on macOS ships without root certificates -> use certifi or the Mac's own bundle."""
    import os, ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    for f in ("/etc/ssl/cert.pem", "/usr/local/etc/openssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
        if os.path.exists(f):
            try:
                return ssl.create_default_context(cafile=f)
            except Exception:
                pass
    return ssl.create_default_context()


_SSL = _ssl_ctx()


def _post(url, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "ignore")
        except Exception:
            detail = ""
        raise ApiError(e.code, detail)


def gemini(parts, system, key, model=None, timeout=45, temperature=0.4):
    """One Gemini call (text and/or images) with model fallback. Returns parsed JSON (+ 'model')."""
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json",
                                 "thinkingConfig": {"thinkingBudget": 0}}}  # no long "thinking" -> answers in a few seconds
    errs = []
    for mdl in ([model] if model else []) + [m for m in MODELS if m != model]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent?key={key}"
        try:
            try:
                j = _post(url, body, timeout)
            except ApiError as e:
                if e.code != 400 or "API key" in (e.detail or ""):
                    raise
                b2 = json.loads(json.dumps(body))  # some models reject thinkingConfig / json mode -> simpler request
                b2["generationConfig"].pop("thinkingConfig", None)
                try:
                    j = _post(url, b2, timeout)
                except ApiError as e2:
                    if e2.code != 400:
                        raise
                    b2["generationConfig"].pop("responseMimeType", None)
                    j = _post(url, b2, timeout)
            txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
            res = _extract_json(txt)
            if isinstance(res, dict):
                res["model"] = mdl
            return res
        except ApiError as e:
            detail = (e.detail or "")[:300]
            errs.append(f"{mdl}: {e.code} {detail}")
            m2 = re.search(r"use models/([\w.\-]+)", detail)  # Google tells us the replacement model
            if m2 and m2.group(1) not in MODELS:
                MODELS.insert(0, m2.group(1))
            if e.code in (400, 401, 403) and "API key" in detail:
                raise RuntimeError("Gemini API key galat hai. Settings (⚙️) mein sahi key daalo.")
            continue  # 404 model not found / 429 limit / 503 busy -> try next model
        except (socket.timeout, TimeoutError):
            errs.append(f"{mdl}: timeout")
            continue
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)):
                errs.append(f"{mdl}: timeout"); continue
            raise RuntimeError(f"Internet/Gemini se connect nahi hua ({e}). Offline mode se kar raha hoon.")
        except (KeyError, IndexError, ValueError) as e:
            errs.append(f"{mdl}: bad answer {e}")
    raise RuntimeError("Gemini se jawab nahi aaya: " + " || ".join(e[:120] for e in errs)[:500])


def ask_gemini(msg, plan, media, key, model=None, history=None, ref=None, timeout=45):
    prompt = {"MEDIA": _media_summary(media), "CURRENT_PLAN": plan, "RECENT_CHAT": (history or [])[-6:], "USER": msg}
    if ref and not ref.get("error"):
        prompt["REFERENCE_CLIP"] = {k: ref.get(k) for k in ("summary", "aspect", "avg_shot", "style", "bpm", "beat_synced", "color", "motion")}
    return gemini([{"text": json.dumps(prompt, ensure_ascii=False)}], SYSTEM, key, model, timeout)


# ---------------------------------------------------------------- AI ki aankhein: Gemini looks at the footage
def _img(jpg):
    return {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpg).decode()}}


VISION_SYSTEM = """You are a senior video editor's assistant looking at frames from ONE raw clip (each frame labelled with its time in seconds).
Describe what happens so an editor can pick moments. Reply JSON only:
{"summary": "<one short Hinglish line: kya ho raha hai>",
 "tags": ["<3-8 short tags: e.g. dulhan, varmala, dance, couple, family, decor, close-up, wide, slow, outdoor, night, crowd, emotional, funny>"],
 "shot": "close-up|medium|wide|detail|mixed",
 "moments": [{"t": <seconds>, "what": "<short>", "score": <1-10 how good/usable/emotional this moment is>}],
 "problems": ["<blur / dark / shaky / someone blocking / camera adjusting / nothing happening>"],
 "story_role": "opening|build_up|highlight|emotional|closing|b_roll"}
Score high for faces, smiles, emotion, action, beautiful composition. Score low for blur, darkness, backs of heads, camera fumbling."""


def vision_describe(frames, key, model=None, name=""):
    """frames: [(t, jpg_bytes)] from one clip -> what's in it + best moments."""
    parts = [{"text": f"Clip: {name}. {len(frames)} frames:"}]
    for t, jpg in frames:
        parts += [{"text": f"t={t:.1f}s"}, _img(jpg)]
    return gemini(parts, VISION_SYSTEM, key, model, timeout=60, temperature=0.2)


REVIEW_SYSTEM = """You are a strict senior video editor reviewing a PREVIEW of an edit before the client sees it.
You get frames sampled from the preview (with times), the edit PLAN (timeline of clips), the user's request and clip notes.
Find real problems only: wrong/odd shot order for the story, same shot repeated, dark/blurry/shaky shot used, faces cut off by the
crop, text covering faces or unreadable, colour looking off, boring opening (first 2s must hook), weak ending, request not fulfilled.
Then fix them by returning a corrected FULL plan (same JSON PLAN format, keep music/aspect unless they are the problem).
Reply JSON only:
{"score": <1-10 how good the edit is now>, "issues": ["<short Hinglish>"], "fixed_plan": <full corrected PLAN or null if score >= 8>}
""" + SCHEMA_DOC


def review_preview(frames, plan, request, media, key, model=None):
    notes = _media_summary(media)
    parts = [{"text": json.dumps({"USER_REQUEST": request, "PLAN": plan, "CLIP_NOTES": notes}, ensure_ascii=False)}]
    for t, jpg in frames:
        parts += [{"text": f"preview t={t:.1f}s"}, _img(jpg)]
    return gemini(parts, REVIEW_SYSTEM, key, model, timeout=75, temperature=0.2)


# ---------------------------------------------------------------- offline fallback
COLOR_WORDS = {"cinematic": "cinematic", "movie": "cinematic", "film": "film", "teal": "teal_orange", "orange": "teal_orange",
               "warm": "warm", "garam": "warm", "cool": "cool", "thanda": "cool", "vintage": "vintage", "purana": "vintage",
               "retro": "vintage", "black and white": "bw", "black white": "bw", "b&w": "bw", "bw": "bw", "vivid": "vivid",
               "colourful": "vivid", "colorful": "vivid", "moody": "moody", "dark": "moody", "bright": "bright",
               "pastel": "pastel", "neon": "neon", "wedding": "wedding", "shaadi": "wedding"}
TRANS_WORDS = {"fade": "fade", "black": "fadeblack", "white": "fadewhite", "dissolve": "dissolve", "slide": "slideleft",
               "wipe": "wipeleft", "circle": "circleopen", "zoom transition": "zoomin", "zoom": "zoomin", "blur": "hblur",
               "pixel": "pixelize", "radial": "radial", "smooth": "smoothleft", "squeeze": "squeezeh"}


def offline(msg, plan, media, ref=None):
    m = msg.lower()
    if ref and not ref.get("error") and any(w in m for w in ["reference", "refrence", "refernce", "waisa", "vaisa", "jaisa", "same style", "copy style"]):
        plan = copy.deepcopy(plan)
        songs = [n for n, x in media.items() if x["kind"] == "audio"]
        ref_song = next((n for n in songs if media[n].get("ref_song")), None)
        other = [n for n in songs if n != ref_song]
        want_ref_song = any(w in m for w in ["song", "gaana", "gana", "music", "audio"]) and "reference" in m.replace("refrence", "reference").replace("refernce", "reference")
        pick = ref_song if (want_ref_song or not other) and ref_song else (other[0] if other else None)
        extra = ""
        if pick:
            plan["music"] = {"file": pick, "volume": 1.0}
            extra = f" Gaana {'reference wala hi' if pick == ref_song else repr(pick)} lagaya, cuts uski beat pe."
        return {"reply": f"Reference padh liya: {ref.get('summary', '')}. Ussi rhythm, transitions aur color mein aapki best clips jod di.{extra} ▶ Preview dekho.",
                "plan": plan, "auto": {"style": "reference"}, "model": "offline"}
    plan = copy.deepcopy(plan)
    said, auto = [], None
    vids = [n for n, x in media.items() if x["kind"] in ("video", "image")]
    songs = [n for n, x in media.items() if x["kind"] == "audio"]
    if any(w in m for w in ["analy", "kaunsi", "konsi", "kaisi", "achhi clip", "best clip", "check"]):
        lines = []
        for n in vids:
            a = media[n].get("analysis") or {}
            if a:
                lines.append(f"{n}: {a.get('score', '?')}/10 — {a.get('summary', '')}")
        return {"reply": "Clip report:\n" + ("\n".join(lines) or "Abhi koi clip analyze nahi hui."), "plan": None, "auto": None}
    if any(w in m for w in ["reel", "short", "insta", "9:16", "vertical"]): plan["aspect"] = "9:16"; said.append("9:16 reel size")
    if any(w in m for w in ["youtube", "16:9", "horizontal", "landscape"]): plan["aspect"] = "16:9"; said.append("16:9 size")
    if "1:1" in m or "square" in m: plan["aspect"] = "1:1"; said.append("square size")
    song = next((s for s in songs if s.lower().split(".")[0] in m), songs[0] if songs else None)
    want_song = any(w in m for w in ["song", "gaana", "gana", "music", "beat", "audio laga"])
    if want_song and song:
        plan["music"] = {**(plan.get("music") or {}), "file": song, "volume": 1.0}
        said.append(f"gaana '{song}' lagaya")
    tr = next((v for k, v in TRANS_WORDS.items() if k in m), None) if any(w in m for w in ["transition", "transtion", "transection", "fade", "slide", "wipe", "dissolve"]) else None
    if any(w in m for w in ["beat", "sync", "edit bana", "edit karo", "edit kr", "reel bana", "video bana", "jodo", "join", "auto", "raw", "bana do", "banao"]) and vids:
        style = ("reel" if "fast" in m or "tez" in m else "calm" if any(w in m for w in ["slow", "calm", "shant"])
                 else "cinematic" if re.search(r"cinematic (edit|video|style)|movie (jaisa|style)", m) else "energetic")
        tgt = re.search(r"(\d+)\s*(sec|second|s\b)", m)
        auto = {"style": style, "target": float(tgt.group(1)) if tgt else None, "beats_per_cut": "auto",
                "transition": tr or ("fade" if style in ("calm", "cinematic") else "cut"), "motion": "auto"}
        said.append(f"{style} edit {'gaane ki beat pe ' if plan.get('music') else ''}banaya")
    elif tr and plan.get("clips"):
        for i, c in enumerate(plan["clips"]):
            if i: c["transition"], c["trans_dur"] = tr, 0.4
        said.append(f"sab clips ke beech '{tr}' transition")
    look = next((v for k, v in COLOR_WORDS.items() if k in m), None) if any(w in m for w in ["color", "colour", "grade", "grading", "look", "filter", "lut"] + list(COLOR_WORDS)) else None
    if look:
        plan.setdefault("color", {})["preset"] = look; said.append(f"'{look}' color grade")
    if "slow" in m and "motion" in m and plan.get("clips"):
        for c in plan["clips"]: c["speed"] = 0.5
        said.append("slow motion")
    for k, e in [("vignette", "vignette"), ("grain", "grain"), ("letterbox", "letterbox"), ("black bar", "letterbox"),
                 ("flash", "beat_flash"), ("glow", "glow"), ("sharp", "sharpen")]:
        if k in m:
            fx = plan.setdefault("effects", [])
            if e not in fx: fx.append(e)
            said.append(e)
    q = re.search(r"[\"“'](.+?)[\"”']", msg)
    if q and any(w in m for w in ["text", "title", "likh", "naam"]):
        plan.setdefault("texts", []).append({"text": q.group(1), "start": 0.3, "end": 3.5, "pos": "center", "size": 90, "anim": "pop"})
        said.append(f"title '{q.group(1)}'")
    if "fade out" in m or "end fade" in m: plan["fade_out"] = 1.0; said.append("end mein fade out")
    if not said:
        return {"reply": "Offline mode mein main ye samajh paata hoon: 'reel banao gaane ki beat pe', 'cinematic color', "
                         "'fade transition', 'text likho \"Mera Title\"', 'vignette', 'slow motion', 'clips analyze karo'. "
                         "Kuch bhi bolne ke liye ⚙️ mein free Gemini key daalo.", "plan": None, "auto": None}
    return {"reply": "Ho gaya: " + ", ".join(said) + ". ▶ Preview dabao.", "plan": plan, "auto": auto, "model": "offline"}


def think(msg, plan, media, key=None, model=None, history=None, ref=None):
    if key:
        try:
            return ask_gemini(msg, plan, media, key, model, history, ref)
        except RuntimeError as e:
            r = offline(msg, plan, media, ref)
            r["reply"] = f"⚠️ {e}\n" + r["reply"]
            return r
    return offline(msg, plan, media, ref)


def validate(plan, media):
    """Clamp everything the AI returned to safe values so ffmpeg never breaks."""
    p = copy.deepcopy(plan or {})
    p["aspect"] = p.get("aspect") if p.get("aspect") in engine.ASPECTS else "9:16"
    p["fps"] = int(p.get("fps") or 30) if 12 <= int(p.get("fps") or 30) <= 60 else 30
    good = []
    for c in p.get("clips") or []:
        f = c.get("file")
        if f not in media or media[f]["kind"] not in ("video", "image"):
            continue
        dur = (media[f].get("analysis") or {}).get("duration") or 5.0
        a = max(0.0, min(float(c.get("in", 0) or 0), dur - 0.1))
        b = max(a + 0.1, min(float(c.get("out", dur) or dur), dur))
        c.update({"in": round(a, 3), "out": round(b, 3),
                  "speed": max(0.25, min(4.0, float(c.get("speed") or 1))),
                  "motion": c.get("motion") if c.get("motion") in engine.MOTIONS else "none",
                  "transition": c.get("transition") if c.get("transition") in engine.TRANSITIONS else "cut",
                  "trans_dur": max(0.1, min(1.5, float(c.get("trans_dur") or 0.4)))})
        good.append(c)
    p["clips"] = good
    mu = p.get("music") or {}
    if mu.get("file") not in media:
        mu = {}
    p["music"] = mu
    col = p.get("color") or {}
    if col.get("preset") not in engine.LOOKS:
        col["preset"] = "none"
    if col.get("lut") and col["lut"] not in media:
        col.pop("lut")
    p["color"] = col
    p["effects"] = [e for e in (p.get("effects") or []) if e in engine.EFFECTS]
    p["texts"] = [t for t in (p.get("texts") or []) if isinstance(t, dict) and t.get("text")]
    return p
