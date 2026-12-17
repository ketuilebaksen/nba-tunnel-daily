#!/usr/bin/env python3
"""
assemble.py — final video builder.

- Hook (section 0): fast Vox-style cuts from b-roll, white-flash transitions,
  bottom captions + occasional big keyword pops synced to narration.
- Body: info cards + b-roll interludes + slow ken-burns photo segments.
- Audio: narration (+12 dB) + owner's background music (-18.5 dB, looped,
  faded) + at most ~5 transition SFX per video. Final loudness normalized.
- Quality: lanczos scaling + light sharpen, CRF 18.

Usage: python3 scripts/assemble.py content/current/script.json
"""
import datetime, glob, json, os, random, re, subprocess, sys

# --- Takilma korumasi -------------------------------------------------------
# 17 Aralik'ta uc video kurguda donup 1,5 saat bekledi; komutlarin hicbirinde
# sure siniri yoktu. Artik sinir verilmemis her komut SUBPROC_TIMEOUT
# saniyede (varsayilan 600) kesilir ve bir kez yeniden denenir; ikinci kez de
# takilirsa hata verir. Komutlar klavye girisini (stdin) beklemesin diye
# stdin kapatilir. Normal bir komut 3 dakikayi gecmiyor.
_SP_RUN = subprocess.run
_SP_TIMEOUT = int(os.environ.get("SUBPROC_TIMEOUT", "600") or 600)


def _sp_run_guarded(*args, **kw):
    if "stdin" not in kw and "input" not in kw:
        kw["stdin"] = subprocess.DEVNULL
    if kw.get("timeout") is not None:
        return _SP_RUN(*args, **kw)
    kw["timeout"] = _SP_TIMEOUT
    for attempt in (1, 2):
        try:
            return _SP_RUN(*args, **kw)
        except subprocess.TimeoutExpired as e:
            c = e.cmd if isinstance(e.cmd, str) else " ".join(map(str, e.cmd))
            print(f"[assemble] KOMUT TAKILDI ({_SP_TIMEOUT} sn, deneme "
                  f"{attempt}/2): {c[:300]}", flush=True)
            if attempt == 2:
                raise


subprocess.run = _sp_run_guarded
# ---------------------------------------------------------------------------

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FPS = 24
FONT = os.path.join(BASE, "assets", "Anton-Regular.ttf")
CUT_LEN = 2.8            # seconds per hook cut (fast)
BODY_CUT = 3.4           # seconds per body cut (calmer, professional)
BODY_BROLL_EVERY = 4     # every Nth body paragraph -> b-roll interlude
NARR_GAIN = float(os.environ.get("NARR_GAIN", "12.0"))     # dB
MUSIC_GAIN = float(os.environ.get("MUSIC_GAIN", "-18.5"))  # dB
# 16 Aralik: konusmaci zor duyuluyordu, muzik kisildi. channel.json'daki
# "music_trim_db" muzigi bu kanal icin o kadar dB asagi (eksi) ya da yukari
# ceker; 0 eski seviye. Depo degiskeni MUSIC_GAIN verilirse yine o gecerli.
try:
    import channel as _CHM
    MUSIC_GAIN += float(_CHM.get("music_trim_db", 0) or 0)
except Exception:
    pass
NARR_PEAK = float(os.environ.get("NARR_PEAK_DBFS", "-3.0"))  # safe headroom
SFX_GAIN = float(os.environ.get("SFX_GAIN", "-15"))        # dB
MAX_SFX = int(os.environ.get("MAX_SFX", "5"))
# CRF 16 gorsel olarak kusursuzdu ama 32 dakikalik bir video 2.2 GB ediyordu ve
# GitHub tek dosyada 2 GB'i kabul etmiyor. CRF 20 gozle ayirt edilemeyecek kadar
# yakin, dosyayi yariya indiriyor. YouTube zaten yeniden kodluyor.
# Daha keskin isteyen depo degiskeni CRF_CUT=16 ile geri alabilir.
CRF_CUT = os.environ.get("CRF_CUT", "20")      # b-roll cuts (lower = sharper)
CRF_PHOTO = os.environ.get("CRF_PHOTO", "20")
PRESET = os.environ.get("X264_PRESET", "fast")
SHARPEN = os.environ.get("SHARPEN", "0") == "1"  # off: keep source look
OVERLAY_KINDS = ["speech", "lower3", "comic", "chat"]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import channel as CH
    CUT_LEN = float(CH.get("hook_cut", CUT_LEN))
    BODY_CUT = float(CH.get("body_cut", BODY_CUT))
    OVERLAY_KINDS = CH.get("overlay_kinds", OVERLAY_KINDS)
    OVERLAY_EVERY = float(CH.get("overlay_every_sec", 25))
    CLIP_OFFSET = int(CH.get("clip_offset", 37))
    BOUNCE = bool(CH.get("bounce", True))
    PHOTO_ZOOM = float(CH.get("photo_zoom", 0.08))
    BRAND = CH.get("name", "NY KNICKS DAILY")
    PALETTE = CH.get("palette", {})
except Exception as _e:
    print(f"[assemble] channel config default ({_e})")
    OVERLAY_EVERY, CLIP_OFFSET, BOUNCE, PHOTO_ZOOM = 25.0, 37, True, 0.08
    BRAND, PALETTE = "NY KNICKS DAILY", {}

# How long the Vox-style opener runs before the hook falls back to fast cuts.
HOOK_MAX = float(os.environ.get("HOOK_MAX", "9"))

# Variety inside the body. CUTIN_RATE is how often a cut re-frames the same
# footage instead of jumping elsewhere; SLOWMO is the speed of a punch-line
# shot (0 turns it off) and SLOWMO_EVERY is the minimum gap between two.
CUTIN_RATE = float(os.environ.get("CUTIN_RATE", "0.22"))
SLOWMO = float(os.environ.get("SLOWMO", "0.6"))
SLOWMO_EVERY = float(os.environ.get("SLOWMO_EVERY", "30"))
AMBIENT_UNDER = float(os.environ.get("AMBIENT_UNDER", "26"))  # dB below voice

# The opener opens on footage rather than on a photo. Set OPENER_FOOTAGE=0 to
# go back to the 2.5D still.
OPENER_FOOTAGE = os.environ.get("OPENER_FOOTAGE", "1") != "0"

# The branded opener runs silent, so the video starts with a few seconds of
# nobody talking. Set INTRO=0 and the video opens on the first spoken word.
# ---------------------------------------------------------- kurgu stili
# 15 Aralik: kalip gorunen yazilar kaldirildi. Her parca channel.json'dan
# acilip kapanabiliyor; ayni adli depo degiskeni (BUYUK HARF) onu ezer.
def _sw(key, default=True):
    v = os.environ.get(key.upper())
    if v in (None, ""):
        try:
            import channel as _C
            v = _C.get(key, default)
        except Exception:
            v = default
    return str(v).lower() not in ("0", "false", "no", "off")

POPUPS = _sw("popups")          # konusma/mesaj balonu, BOOM!, alt bant
HOOK_PAGES = _sw("hook_pages")  # acilista ucan baslik sayfalari
OUTRO_ON = _sw("outro")         # "THANKS FOR WATCHING" kapanis karti
INTRO_ON = _sw("intro")
KENBURNS = _sw("kenburns")      # her goruntuye sakin yakinlasma / kaydirma         # kanal adi acilis karti (+ INTRO=0 ortam degiskeni)

RHYTHM = None          # (envelope, hop) once the narration has been read

def run(cmd):
    subprocess.run(cmd, check=True)

def ffdur(path):
    r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
                        "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0

def esc(text, maxlen=40):
    """On-screen caption text, safe for an ffmpeg drawtext value.

    The value is wrapped in single quotes inside the filtergraph, and ffmpeg
    offers no way to put a single quote *inside* those quotes — a backslash
    does not help. An apostrophe therefore closed the string early and the
    rest of the filter was parsed as garbage ("No such filter: 't/0.22'").
    So quotes, colons, percent signs and backslashes are dropped outright
    rather than escaped: nothing special is left to go wrong.
    """
    t = str(text)
    for ch in ("'", "‘", "’", "`", "\"", "“", "”", "\\", "%", ":"):
        t = t.replace(ch, " " if ch in (":",) else "")
    t = re.sub(r"[^0-9A-Za-z ÇĞİÖŞÜçğıöşü\-\.\$]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.upper()[:maxlen].strip()

def media_lib(sub, exts):
    files = []
    for e in exts:
        files += glob.glob(os.path.join(BASE, "work", sub, "**", e), recursive=True)
    return sorted(set(files))

class Broll:
    def __init__(self, rng):
        self.rng = rng
        self.clips = []
        for f in media_lib("broll", ("*.mp4", "*.mov", "*.mkv", "*.webm", "*.m4v",
                                     "*.MP4", "*.MOV")):
            d = ffdur(f)
            if d >= 3.0:
                self.clips.append((f, d))
        self.rng.shuffle(self.clips)
        # start each day at a different point so consecutive videos don't
        # reuse the same clips in the same spots
        self.i = (datetime.date.today().toordinal() * CLIP_OFFSET) % max(1, len(self.clips))
        self.recent = []
        self.cooldown = int(os.environ.get("BROLL_COOLDOWN", "8"))
        print(f"[assemble] b-roll: {len(self.clips)} clips (offset {self.i})")

    def any(self):
        return len(self.clips) > 0

    def pick(self, need, avoid_repeat=True):
        """Next clip. Round-robin was perfectly cyclic, so the same footage
        came back in the same order every time and the video felt looped.
        Now we keep a short memory and take a clip that has not been on
        screen recently, chosen at random among those."""
        n = len(self.clips)
        if not avoid_repeat or n <= 2:
            f, d = self.clips[self.i % n]
            self.i += 1
        else:
            cool = min(self.cooldown, n - 1)
            fresh = [k for k in range(n) if k not in self.recent[-cool:]]
            k = self.rng.choice(fresh) if fresh else self.i % n
            f, d = self.clips[k]
            self.recent.append(k)
            self.i += 1
        return f, self.rng.uniform(0, max(0.0, d - need - 0.2))

    def last(self):
        """The clip just used — for a cut-in to the same moment."""
        if not self.recent:
            return None
        return self.clips[self.recent[-1]]

# ---------------------------------------------------------------- yeni/eski
# Bu ayin videolarinda goruntunun belli bir yuzdesi YENI yuklenen stoktan
# gelsin isteniyor. Havuzu %70 yeni klipten kurmak yetmiyor: secici ard
# arda ayni cekimden klip koymamak icin aile degistirmeye calisiyor ve yeni
# klipler genelde eski kliplerden farkli bir isim ailesinde oldugu icin
# secim yeni/eski/yeni/eski diye donup orani %50'ye cekiyor. Olctuk, oyle
# oluyor. O yuzden oran burada, secimin kendisinde tutuluyor.
#
# Hangi klibin yeni oldugunu is akisi work/broll_new.txt dosyasina yaziyor
# (release etiketi + dosya adi). Etikete bakmiyoruz cunku yeni klipler
# bazen broll'e, bazen broll2'ye yuklendi — olcut dosyanin yuklenme tarihi.
NEW_MIX = float(os.environ.get("NEW_STOCK_SHARE", "70")) / 100.0

def _new_clip_set():
    path = os.path.join(BASE, "work", "broll_new.txt")
    out = set()
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 2 and parts[1]:
                    out.add((parts[0], parts[1]))
    except OSError:
        pass
    return out

def _install_new_old_mix(cls):
    """Mevcut secim mantigini bozmadan uzerine oran kontrolu koy.

    pick() yeniden yazilmiyor, sarmalaniyor: her cagri kendi sogutma,
    aile ve gorsel benzerlik kurallarini aynen uyguluyor; biz sadece
    gelen klip yanlis gruptansa birkac kez yeniden cekiyoruz.
    """
    new_set = _new_clip_set()
    if not new_set or not (0.0 < NEW_MIX < 1.0):
        print("[assemble] yeni/eski karisimi uygulanmadi "
              f"({len(new_set)} yeni klip isaretli, hedef %{NEW_MIX*100:.0f})")
        return

    def is_new(path):
        parts = os.path.normpath(path).split(os.sep)
        return len(parts) >= 2 and (parts[-2], parts[-1]) in new_set

    base_pick = cls.pick

    def pick(self, need, *a, **kw):
        shown = getattr(self, "_mix_total", 0)
        fresh = getattr(self, "_mix_new", 0)
        want_new = fresh < NEW_MIX * (shown + 1)
        res = base_pick(self, need, *a, **kw)
        for _ in range(6):
            if is_new(res[0]) == want_new:
                break
            res = base_pick(self, need, *a, **kw)
        self._mix_total = shown + 1
        self._mix_new = fresh + (1 if is_new(res[0]) else 0)
        return res

    cls.pick = pick
    cls._mix_installed = True
    print(f"[assemble] yeni/eski karisimi acik: hedef %{NEW_MIX*100:.0f} yeni "
          f"({len(new_set)} klip yeni olarak isaretli)")

_install_new_old_mix(Broll)

def broll_cut(src, start, dur, out, caption=None, big_word=None, flash=True,
              zoom=1.0, slow=1.0):
    """One cut of stock footage.

    `zoom` above 1 crops in tighter — cutting from a wide to a tight framing of
    the same footage reads as a second camera and costs nothing.
    `slow` below 1 stretches time: we pull `dur * slow` seconds of source and
    slow them to fill `dur`, which is what an editor does on a punch line.
    """
    grab = dur * slow
    wide = int(1920 * zoom) // 2 * 2
    tall = int(1080 * zoom) // 2 * 2
    vf = [f"scale={wide}:{tall}:force_original_aspect_ratio=increase:"
          "flags=lanczos+accurate_rnd+full_chroma_int",
          f"crop={wide}:{tall}",
          "crop=1920:1080" if zoom > 1.0 else "null",
          f"fps={FPS}"]
    vf = [f for f in vf if f != "null"]
    if slow < 1.0:
        vf.insert(0, f"setpts=PTS/{slow:.3f}")
    if SHARPEN:
        vf.insert(2, "unsharp=3:3:0.3:3:3:0.0")
    static_vf = list(vf)
    if KENBURNS:
        # Her kesimde farkli, sakin bir kamera hareketi (kenburns.py).
        # Yazilar hareketten SONRA ekleniyor: goruntu kayarken yazi sabit.
        import kenburns as KB
        vf = ([f"setpts=PTS/{slow:.3f}"] if slow < 1.0 else []) + [
            "scale=1920:1080:force_original_aspect_ratio=increase:"
            "flags=lanczos+accurate_rnd+full_chroma_int",
            "crop=1920:1080", f"fps={FPS}"] + (
            ["unsharp=3:3:0.3:3:3:0.0"] if SHARPEN else []) + [
            KB.move(dur, FPS, base=zoom)]
    n_plain = len(vf)          # everything after this point is text overlay
    # transition flash disabled (owner preference)
    if caption:
        vf.append(
            f"drawtext=fontfile='{FONT}':text='{esc(caption)}':"
            f"fontsize=62:fontcolor=white:x=(w-text_w)/2:y=h-150:"
            f"borderw=5:bordercolor=black@0.9:shadowx=3:shadowy=3:shadowcolor=black@0.5")
    if big_word:
        vf.append(
            f"drawtext=fontfile='{FONT}':text='{esc(big_word, 24)}':"
            f"fontsize=132:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2-60:"
            f"borderw=7:bordercolor=black@0.85:alpha='min(1,t/0.22)'")
    def _encode(filters):
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}",
             "-t", f"{grab:.3f}", "-i", src,
             "-t", f"{dur:.3f}", "-vf", ",".join(filters), "-r", str(FPS),
             "-c:v", "libx264", "-preset", PRESET, "-crf", CRF_CUT,
             "-x264-params", "aq-mode=3:psy-rd=1.0",
             "-pix_fmt", "yuv420p", "-an", out])
    try:
        _encode(vf)
    except subprocess.CalledProcessError:
        # a caption must never cost us the whole video — drop the text and go on
        print(f"[assemble] text overlay failed on {os.path.basename(src)} "
              f"— rendering this cut without it", flush=True)
        try:
            _encode(vf[:n_plain])
        except subprocess.CalledProcessError:
            if not KENBURNS:
                raise
            print("[assemble] kamera hareketi basarisiz — bu kesim sabit", flush=True)
            _encode(static_vf)

def photo_segment(img, dur, out, caption=None):
    frames = max(2, round(dur * FPS))
    # slow, professional ken-burns: 1.00 -> 1.08 across the whole segment
    z = f"min(1+{PHOTO_ZOOM}*on/{frames},{1 + PHOTO_ZOOM})"
    # A panoramic photo (a stadium shot, say) scaled to 2400 wide comes out far
    # shorter than 1350, and cropping to a size larger than the frame is an
    # ffmpeg error, not a no-op — one such photo used to kill the whole render.
    # force_original_aspect_ratio=increase guarantees both sides reach the
    # target first, so the crop always has something to cut from.
    plain = (f"scale=2400:1350:force_original_aspect_ratio=increase:"
             f"flags=lanczos+accurate_rnd,crop=2400:1350,"
             f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
             f":s=1920x1080:fps={FPS},format=yuv420p")
    if KENBURNS:
        import kenburns as KB
        plain = (f"scale=1920:1080:force_original_aspect_ratio=increase:"
                 f"flags=lanczos+accurate_rnd,crop=1920:1080,fps={FPS},"
                 f"{KB.move(dur, FPS)},format=yuv420p")
    vf = plain
    if caption:
        vf += (f",drawtext=fontfile='{FONT}':text='{esc(caption)}':"
               f"fontsize=62:fontcolor=white:x=(w-text_w)/2:y=h-150:"
               f"borderw=5:bordercolor=black@0.9:"
               f"shadowx=3:shadowy=3:shadowcolor=black@0.5")

    def _encode(filters):
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", img,
             "-vf", filters, "-t", f"{dur:.3f}", "-r", str(FPS),
             "-c:v", "libx264", "-preset", PRESET, "-crf", CRF_PHOTO,
             "-pix_fmt", "yuv420p", "-an", out])
    try:
        _encode(vf)
    except subprocess.CalledProcessError:
        print(f"[assemble] caption failed on {os.path.basename(img)} "
              f"— rendering the photo without it", flush=True)
        _encode(plain)

def card_segment(card, dur, idx, out, overlay=None):
    frames = max(2, round(dur * FPS))
    z = "min(1.0+0.00022*on,1.12)" if idx % 2 == 0 else "max(1.12-0.00022*on,1.0)"
    base = (f"[0:v]scale=2400:1350:flags=lanczos,zoompan=z='{z}':d={frames}"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080:fps={FPS},"
            f"format=yuv420p[bg]")
    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", card]
    if not overlay:
        cmd += ["-filter_complex", base, "-map", "[bg]"]
    else:
        png, kind, at, bw, bh = (overlay["png"], overlay["kind"], overlay["at"],
                                 overlay["w"], overlay["h"])
        cmd += ["-i", png]
        if kind == "comic":
            x = (1920 - bw) // 2 + (170 if idx % 2 == 0 else -170)
            y = max(60, (1080 - bh) // 2 - 190)
            fc = (base +
                  f";[1:v]scale=iw*0.55:-1[c1];[1:v]scale=iw*1.18:-1[c2];"
                  f"[bg][c1]overlay=x={x + int(bw*0.22)}:y={y + int(bh*0.22)}:"
                  f"enable='between(t,{at:.2f},{at + 0.09:.2f})'[t1];"
                  f"[t1][c2]overlay=x={x - int(bw*0.09)}:y={y - int(bh*0.09)}:"
                  f"enable='between(t,{at + 0.09:.2f},{at + 0.18:.2f})'[t2];"
                  f"[t2][1:v]overlay=x={x}:y={y}:enable='gte(t,{at + 0.18:.2f})'[vo]")
        else:
            if kind == "chat":
                x, yt = 1920 - bw - 140, 470
            elif kind == "lower3":
                x, yt = 110, 1080 - bh - 210
            else:  # speech
                x, yt = 140, 520
            # bounce-in from below: damped overshoot settling at yt
            yex = (f"{yt}+340*exp(-7.5*(t-{at:.2f}))*cos(9*(t-{at:.2f}))")
            fc = (base + f";[bg][1:v]overlay=x={x}:y='{yex}':"
                  f"enable='gte(t,{at:.2f})'[vo]")
        cmd += ["-filter_complex", fc, "-map", "[vo]"]
    cmd += ["-t", f"{dur:.3f}", "-r", str(FPS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-an", out]
    run(cmd)


def apply_overlay(vin, overlay, vout, idx=0):
    """Second pass: composite a bubble PNG (bounce/pop) onto a rendered segment."""
    png, kind, at, bw, bh = (overlay["png"], overlay["kind"], overlay["at"],
                             overlay["w"], overlay["h"])
    if kind == "comic":
        x = (1920 - bw) // 2 + (170 if idx % 2 == 0 else -170)
        y = max(60, (1080 - bh) // 2 - 190)
        fc = (f"[0:v][1:v]overlay=x={x}:y={y}:enable='gte(t,{at + 0.18:.2f})'[vo];"
              f"[1:v]scale=iw*0.55:-1[c1];[1:v]scale=iw*1.18:-1[c2]")
        fc = (f"[1:v]scale=iw*0.55:-1[c1];[1:v]scale=iw*1.18:-1[c2];"
              f"[0:v][c1]overlay=x={x + int(bw*0.22)}:y={y + int(bh*0.22)}:"
              f"enable='between(t,{at:.2f},{at + 0.09:.2f})'[t1];"
              f"[t1][c2]overlay=x={x - int(bw*0.09)}:y={y - int(bh*0.09)}:"
              f"enable='between(t,{at + 0.09:.2f},{at + 0.18:.2f})'[t2];"
              f"[t2][1:v]overlay=x={x}:y={y}:enable='gte(t,{at + 0.18:.2f})'[vo]")
    else:
        if kind == "chat":
            x, yt = 1920 - bw - 140, 470
        elif kind == "lower3":
            x, yt = 110, 1080 - bh - 210
        else:
            x, yt = 140, 520
        if BOUNCE:
            yex = f"{yt}+340*exp(-7.5*(t-{at:.2f}))*cos(9*(t-{at:.2f}))"
        else:                      # documentary: gentle slide-up, no overshoot
            yex = f"{yt}+120*exp(-4.5*(t-{at:.2f}))"
        fc = f"[0:v][1:v]overlay=x={x}:y='{yex}':enable='gte(t,{at:.2f})'[vo]"
    run(["ffmpeg", "-y", "-v", "error", "-i", vin, "-i", png,
         "-filter_complex", fc, "-map", "[vo]",
         "-c:v", "libx264", "-preset", PRESET, "-crf", CRF_CUT, "-an", vout])

def make_overlay_png(kind, para, sec, i):
    import overlays as OV
    ov_dir = os.path.join(BASE, "work", "overlays")
    os.makedirs(ov_dir, exist_ok=True)
    png = os.path.join(ov_dir, f"o_{i:04d}.png")
    lines = para.get("card_lines") or [para.get("card_title", "")]
    txt = lines[-1] if len(lines) > 1 else lines[0]
    if kind == "comic":
        word = re.sub(r"[^A-Za-z ]", "", str(para.get("card_title", ""))).split()
        word = (word[0].upper() + "!") if word else "BOOM!"
        w_, h_ = OV.comic_burst(word[:14], png)
    elif kind == "lower3":
        w_, h_ = OV.lower_third(para.get("card_title", ""), sec["heading"], png)
    elif kind == "chat":
        w_, h_ = OV.speech_bubble(txt, png, chat=True)
    else:
        w_, h_ = OV.speech_bubble(txt, png, chat=False)
    return {"png": png, "kind": kind, "w": w_, "h": h_}

def photo_lookup(photos):
    """map lowercase last-name -> photo path (from photo filenames)."""
    m = {}
    for f in photos:
        stem = os.path.splitext(os.path.basename(f))[0]
        key = stem.split("_")[-1].lower()
        if len(key) >= 4:
            m[key] = f
    return m

def make_intro(broll, seg_dir):
    """Fast branded opener: 2 flash cuts + title card. Returns (files, duration)."""
    files, d_total = [], 0.0
    if not INTRO_ON:
        print("[assemble] intro off — video ilk soylenen kelimeyle basliyor")
        return files, d_total
    if broll.any():
        for k in range(2):
            p = os.path.join(seg_dir, f"intro_cut{k}.mp4")
            if not (os.path.exists(p) and os.path.getsize(p) > 5000):
                src, start = broll.pick(1.1)
                broll_cut(src, start, 1.1, p,
                          big_word=BRAND if k == 1 else None, flash=True)
            files.append(p)
            d_total += 1.1
    card = os.path.join(BASE, "work", "intro.jpg")
    if os.path.exists(card):
        p = os.path.join(seg_dir, "intro_card.mp4")
        if not (os.path.exists(p) and os.path.getsize(p) > 5000):
            frames = max(2, round(2.4 * FPS))
            vf = (f"scale=2400:1350:flags=lanczos,"
                  f"zoompan=z='min(1.0+0.004*on,1.10)':d={frames}"
                  f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080:fps={FPS},"
                  f"format=yuv420p")
            run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", card, "-vf", vf,
                 "-t", "2.4", "-r", str(FPS), "-c:v", "libx264", "-preset", "medium",
                 "-crf", "19", "-an", p])
        files.append(p)
        d_total += 2.4
    return files, d_total

def make_outro(seg_dir):
    if not OUTRO_ON:
        return [], 0.0
    card = os.path.join(BASE, "work", "outro.jpg")
    if not os.path.exists(card):
        return [], 0.0
    p = os.path.join(seg_dir, "outro_card.mp4")
    if not (os.path.exists(p) and os.path.getsize(p) > 5000):
        frames = max(2, round(7.0 * FPS))
        vf = (f"scale=2400:1350:flags=lanczos,"
              f"zoompan=z='min(1.0+0.0006*on,1.08)':d={frames}"
              f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080:fps={FPS},"
              f"format=yuv420p,fade=t=out:st=6.3:d=0.7")
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", card, "-vf", vf,
             "-t", "7.0", "-r", str(FPS), "-c:v", "libx264", "-preset", "medium",
             "-crf", "19", "-an", p])
    return [p], 7.0

def build_opener(out, dur, photos, broll, script, seg_dir):
    """The first seconds: a 2.5D shot with headline pages flying across it.

    Built in two stages so each can fail on its own. The moving shot comes
    first — parallax over a real photo if the cut-out works, otherwise fast
    stock cuts. Then the pages fly over whatever that produced. If the pages
    fail we still ship the shot; if the shot fails we still ship the pages
    over footage. Only a total failure sends the caller back to plain cuts.
    """
    base = os.path.join(seg_dir, "hook_base.mp4")
    made = False

    # The opener now starts on real footage, always. A parallax still at the
    # very top of the video reads as a slideshow; motion from frame one is
    # what holds a viewer. The graphics ride on top of it instead.
    if OPENER_FOOTAGE and broll.any():
        n = max(2, round(dur / 2.0))
        cd = dur / n
        parts = []
        for k in range(n):
            p = os.path.join(seg_dir, f"hook_base_{k}.mp4")
            src, start = broll.pick(cd)
            broll_cut(src, start, cd, p, zoom=1.0 if k % 2 else 1.18)
            parts.append(p)
        lst = os.path.join(seg_dir, "hook_base.txt")
        with open(lst, "w") as f:
            f.write("\n".join(f"file '{p}'" for p in parts) + "\n")
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
             "-i", lst, "-c", "copy", base])
        made = True
        print(f"[assemble] opener: {n} stock cuts", flush=True)

    # Prefer a photo of somebody the opening actually names. A stadium
    # panorama has no subject to lift off the background, so parallax on it
    # either fails outright or looks like a wobble.
    opening = " ".join(p.get("text", "")
                       for sec in script.get("sections", [])[:1]
                       for p in sec.get("paragraphs", [])[:3]).lower()
    def _rank(path):
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        parts = [w for w in re.split(r"[^a-z]+", stem) if len(w) > 3]
        return -sum(1 for w in parts if w in opening)
    photos = sorted(photos, key=_rank)

    if not made and photos:
        try:
            import parallax
            # the opener carries the channel name only when there is no intro
            # card ahead of it, so the brand is never stamped twice
            if INTRO_ON:
                parallax.segment(photos[0], dur, base, crf=CRF_PHOTO,
                                 preset=PRESET, fps=FPS)
            else:
                parallax.hero(photos[0], dur, base, title=BRAND, font=FONT,
                              crf=CRF_PHOTO, preset=PRESET, fps=FPS)
            made = True
            print(f"[assemble] opener: parallax over "
                  f"{os.path.basename(photos[0])}", flush=True)
        except Exception as e:
            print(f"[assemble] parallax opener unavailable ({e})", flush=True)
    if not made:
        if not broll.any():
            raise RuntimeError("no photo and no b-roll for the opener")
        n = max(1, round(dur / 2.2))
        cd = dur / n
        parts = []
        for k in range(n):
            p = os.path.join(seg_dir, f"hook_base_{k}.mp4")
            src, start = broll.pick(cd)
            broll_cut(src, start, cd, p)
            parts.append(p)
        lst = os.path.join(seg_dir, "hook_base.txt")
        with open(lst, "w") as f:
            f.write("\n".join(f"file '{p}'" for p in parts) + "\n")
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
             "-i", lst, "-c", "copy", base])
        print("[assemble] opener: stock cuts (no usable photo)", flush=True)

    try:
        import hook
        hook.vox_pages(base, hook.phrases(script), dur, out,
                       palette=PALETTE, crf=CRF_CUT, preset=PRESET, fps=FPS)
    except Exception as e:
        print(f"[assemble] hook pages skipped ({e})", flush=True)
        run(["ffmpeg", "-y", "-v", "error", "-i", base, "-c", "copy", out])
    return out


# ------------------------------------------------------------------ yuz kesimi
# "Brunson" denirken ekranda Brunson olsun. Fotograflar oyuncunun adiyla
# kayitli oldugu icin isimle dosya adi eslestiriliyor; hangi release'den
# geldigi onemli degil, is akisi hepsini work/photos altina indiriyor.

def _face_cfg(key, default):
    """channel.json degeri, depo degiskeniyle ezilebilir."""
    env = os.environ.get(key.upper())
    if env not in (None, ""):
        return env
    try:
        import channel as _CH
        return _CH.get(key, default)
    except Exception:
        return default

FACE_SYNC = str(_face_cfg("face_sync", 1)).lower() not in ("0", "false", "no", "off")
FACE_SHARE = float(_face_cfg("face_share", 0.55))     # kesimlerin en fazla %40'i
FACE_GAP = float(_face_cfg("face_gap_sec", 5.0))      # ayni yuz icin bekleme

def words_in(item, t0, t1):
    """Bu kesim suresince soylenen kelimeler.

    Ses modunda align.py kelime zamanlarini yaziyor. Metin modunda
    (tts.py) yok, o yuzden paragrafin metnini suresine esit yayiyoruz —
    kelimesi kelimesine degil ama hangi ucte soylendigini tutturuyor.
    """
    ws = item.get("words")
    if ws:
        return [(float(a), b) for a, b in ws if t0 <= float(a) < t1]
    return []

def spread_words(item, para):
    """Kelime zamani yoksa paragraf metninden yaklasik zaman uret."""
    text = str(para.get("text", "")).split()
    if not text:
        return []
    st, du = float(item.get("start", 0.0)), float(item.get("dur", 0.0)) or 1.0
    step = du / max(1, len(text))
    return [(st + i * step, w) for i, w in enumerate(text)]

class FaceCutter:
    """Hangi kesimde kimin fotografi girecegine karar verir.

    Iki sinir var. Oran siniri: video bastan sona vesikalik gosterisine
    donmesin diye kesimlerin en fazla %40'i yuz olabilir. Bekleme suresi:
    ayni kisi bes saniye icinde iki kez gelmesin — isim bir cumlede uc kez
    geciyor diye ayni fotografi uc kez koymanin anlami yok.
    """

    def __init__(self, photos, rng):
        self.rng = rng
        self.enabled = False
        self.used = 0
        self.cuts = 0
        self.last_at = {}
        self.last_path = None
        self.hits = {}
        self.matched_pool = 0
        if not (FACE_SYNC and photos):
            return
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import faces as _F
            self.F = _F
            self.index = _F.build_index(photos)
        except Exception as e:
            print(f"[assemble] yuz kesimi kapali ({e})", flush=True)
            return
        n = len(self.index["full"])
        if n:
            self.enabled = True
            print(f"[assemble] yuz kesimi acik: {n} kisi tanindi "
                  f"({', '.join(sorted(self.index['full'])[:4])}...)", flush=True)

    def want(self, words, t, dur):
        """Bu kesimde bir yuz var mi? Varsa dosya yolu, yoksa None."""
        self.cuts += 1
        if not self.enabled or dur < 1.2 or not words:
            return None
        if self.used + 1 > FACE_SHARE * max(self.cuts, 12):
            return None
        hit = self.F.find(self.index, words)
        if not hit:
            return None
        paths, name, said_at = hit
        if t - self.last_at.get(name, -1e9) < FACE_GAP:
            return None
        # Ayni kisinin birden fazla fotografi varsa sirayla don, ayni kare
        # ikinci kez gelmesin.
        k = self.hits.get(name, 0)
        self.hits[name] = k + 1
        path = paths[k % len(paths)]
        if path == self.last_path and len(paths) > 1:
            path = paths[(k + 1) % len(paths)]
        self.last_at[name] = t
        self.last_path = path
        self.used += 1
        return path

    def lookup(self, words):
        """Sadece "bu metinde kim geciyor" — sayac ve sinir isletmez.
        Paragraf basina konan 2.5D fotograf bunu kullaniyor, boylece iki
        ayri eslestirme mantigi olmuyor."""
        if not self.enabled or not words:
            return None
        hit = self.F.find(self.index, words)
        return hit[0][0] if hit else None

    def pool_pick(self, pool, words):
        """Fotograf gosterilecekse, konusulan kisinin fotografi olsun.

        Eskiden buradaki fotograf karistirilmis desteden geliyordu: metin
        Towns'tan bahsederken ekrana Hart gelebiliyordu. Artik once o
        paragrafta adi gecen kisiye bakiliyor, kimse gecmiyorsa deste
        eskisi gibi devreye giriyor.
        """
        if self.enabled and words:
            hit = self.F.find(self.index, words)
            if hit:
                paths, name, _t = hit
                k = self.hits.get(name, 0)
                self.hits[name] = k + 1
                path = paths[k % len(paths)]
                if path == self.last_path and len(paths) > 1:
                    path = paths[(k + 1) % len(paths)]
                self.last_path = path
                self.matched_pool += 1
                return path, (self.matched_pool % 2 == 0)
        return pool.pick()

    def report(self):
        if self.enabled:
            names = ", ".join(f"{n}x{c}" for n, c in
                              sorted(self.hits.items(), key=lambda x: -x[1])[:6])
            print(f"[assemble] senkron yuz: {self.used} kesim + "
                  f"{self.matched_pool} isme gore foto "
                  f"({self.used * 100 // max(1, self.cuts)}%) — {names}",
                  flush=True)


def main():
    script_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        BASE, "content", "current", "script.json")
    with open(script_path) as f:
        script = json.load(f)
    with open(os.path.join(BASE, "work", "timings.json")) as f:
        tm = json.load(f)

    paras = []
    for si, sec in enumerate(script["sections"]):
        for para in sec["paragraphs"]:
            paras.append((si, sec, para))


    # Yayin grafikleri (scripts/gfx.py): baslik, isim bandi, rakam karti.
    # Kapaliysa ya da cizilemezse GFX None kalir, video grafiksiz devam eder.
    GFX = None
    try:
        import gfx as _GFX
        GFX = _GFX.prepare(script, tm, paras, FPS)
    except Exception as e:
        print(f"[assemble] grafikler atlandi ({e})", flush=True)
    rng = random.Random(datetime.date.today().toordinal() * 6151 + len(paras))
    broll = Broll(rng)
    global RHYTHM
    try:
        import rhythm as RH
        RHYTHM = RH.load(BASE)
    except Exception as e:
        print(f"[assemble] rhythm unavailable ({e})")
        RHYTHM = None
    slow_state = [-999.0]
    photos = media_lib("photos", ("*.jpg", "*.jpeg", "*.png", "*.webp"))
    pmap = photo_lookup(photos)
    print(f"[assemble] photo library: {len(photos)} ({list(pmap)[:6]}...)")
    FACES = FaceCutter(photos, rng)
    seg_dir = os.path.join(BASE, "work", "segs")
    os.makedirs(seg_dir, exist_ok=True)

    concat, section_starts = [], []
    intro_files, INTRO_D = make_intro(broll, seg_dir)
    concat += [f"file '{p}'" for p in intro_files]
    n = len(tm["items"])
    last_popup_t = -999.0
    ov_slot = 0
    for it in tm["items"]:
        i, dur, t0 = it["idx"], it["dur"], it["start"]
        si, sec, para = paras[i]
        if it["para"] == 0 and si > 0:
            section_starts.append(t0)
        card = os.path.join(BASE, "work", "cards", f"c_{i:04d}.jpg")
        seg = os.path.join(seg_dir, f"s_{i:04d}.mp4")
        concat.append(f"file '{seg}'")
        fresh = not (os.path.exists(seg) and os.path.getsize(seg) > 5000)

        is_hook = (si == 0) and broll.any()

        # decide overlay for this paragraph (counters advance even on cache)
        ov_kind = None
        if not is_hook:
            if POPUPS and it["para"] == 0 and si > 0:
                ov_kind = "lower3"          # chapter marker on every section start
                last_popup_t = t0
            elif POPUPS and OVERLAY_KINDS and dur >= 8 and (t0 - last_popup_t) >= OVERLAY_EVERY and para.get("card_lines"):
                ov_kind = OVERLAY_KINDS[ov_slot % len(OVERLAY_KINDS)]
                ov_slot += 1
                last_popup_t = t0

        if is_hook:
            parts = []
            remaining = dur
            # The opener: a 2.5D parallax shot with headline pages flying over
            # it. This is the only place in the video where text arrives in
            # bursts — the first seconds have to earn the rest of the watch.
            if i == 0 and HOOK_PAGES:
                try:
                    od = min(HOOK_MAX, dur)
                    op = os.path.join(seg_dir, "hook_open.mp4")
                    if fresh or not (os.path.exists(op) and
                                     os.path.getsize(op) > 5000):
                        build_opener(op, od, photos, broll, script, seg_dir)
                    parts.append(f"file '{op}'")
                    remaining = max(0.0, dur - od)
                except Exception as e:
                    print(f"[assemble] opener skipped ({e}) — plain hook cuts",
                          flush=True)
                    remaining = dur

            cuts = max(1, round(remaining / CUT_LEN)) if remaining > 0.7 else 0
            cut_d = remaining / cuts if cuts else 0.0
            for k in range(cuts):
                part = os.path.join(seg_dir, f"h_{i:04d}_{k}.mp4")
                if fresh:
                    src, start = broll.pick(cut_d)
                    big = None
                    if cuts >= 3 and k == cuts // 2 and para.get("card_lines"):
                        big = para["card_lines"][0]
                    broll_cut(src, start, cut_d, part,
                              caption=para.get("card_title") if k == 0 else None,
                              big_word=big)
                parts.append(f"file '{part}'")
            if fresh:
                lst = os.path.join(seg_dir, f"h_{i:04d}.txt")
                with open(lst, "w") as f:
                    f.write("\n".join(parts) + "\n")
                run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                     "-i", lst, "-c", "copy", seg])
        else:
            # FOOTAGE-ONLY body: player photo insert (if named) + calm b-roll cuts
            if fresh and broll.any():
                parts = []
                remaining = dur
                ptext = (str(para.get("text", "")) + " " +
                         str(para.get("card_title", ""))).lower()
                photo = None
                for key, path in pmap.items():
                    if key in ptext:
                        photo = path
                        break
                # don't repeat the same words in caption AND lower-third bubble
                cap = None if ov_kind == "lower3" else para.get("card_title")
                if photo and remaining > 5.5:
                    pd = min(6.0, remaining * 0.5)
                    pp = os.path.join(seg_dir, f"b_{i:04d}_photo.mp4")
                    try:
                        # 2.5D first: the subject and the background move at
                        # different speeds, which reads as depth. A flat
                        # ken-burns push is the fallback, not the goal.
                        try:
                            import parallax
                            parallax.segment(photo, pd, pp, caption=cap,
                                             font=FONT, esc=esc,
                                             crf=CRF_PHOTO, preset=PRESET,
                                             fps=FPS)
                        except Exception as pe:
                            print(f"[assemble] flat photo "
                                  f"({os.path.basename(photo)}: {pe})",
                                  flush=True)
                            photo_segment(photo, pd, pp, caption=cap)
                        parts.append(pp)
                        remaining -= pd
                    except Exception as e:
                        # a single unusable photo must never cost the video —
                        # give the time back to the b-roll and carry on
                        print(f"[assemble] photo skipped "
                              f"({os.path.basename(photo)}: {e})", flush=True)
                # Cut lengths come from the voice, not from a stopwatch: the
                # editor cuts where the speaker breathes and moves quicker
                # when the delivery pushes. Falls back to an even grid when
                # the narration cannot be read.
                seg_t0 = t0 + (dur - remaining)
                if RHYTHM:
                    import rhythm as RH
                    lens = RH.cut_points(RHYTHM[0], RHYTHM[1], seg_t0,
                                         remaining, BODY_CUT)
                else:
                    ncuts = max(1, round(remaining / BODY_CUT))
                    lens = [remaining / ncuts] * ncuts

                for k, cd in enumerate(lens):
                    bp = os.path.join(seg_dir, f"b_{i:04d}_{k}.mp4")
                    zoom, slow = 1.0, 1.0

                    # Bu kesim sirasinda bir oyuncunun adi geciyorsa
                    # stok goruntu yerine o kisinin fotografi.
                    here = seg_t0 + sum(lens[:k])
                    fw = words_in(it, here, here + cd) or \
                         [w for w in spread_words(it, para)
                          if here <= w[0] < here + cd]
                    fimg = FACES.want(fw, here, cd)
                    if fimg:
                        try:
                            photo_segment(fimg, cd, bp,
                                          caption=(cap if (k == 0 and not photo)
                                                   else None))
                            parts.append(bp)
                            continue
                        except Exception as fe:
                            print(f"[assemble] yuz karesi atlandi "
                                  f"({os.path.basename(fimg)}: {fe})", flush=True)
                    prev = broll.last()

                    # A cut-in: same footage, tighter framing. Reads as a
                    # second camera and costs nothing but a crop.
                    if k > 0 and prev and rng.random() < CUTIN_RATE:
                        src, d_src = prev
                        start = rng.uniform(0, max(0.0, d_src - cd - 0.2))
                        zoom = 1.28
                    else:
                        src, start = broll.pick(cd)

                    # Slow motion on a punch line, rationed: more than one
                    # every half minute and it stops being an accent.
                    if (SLOWMO and cd >= 2.0 and para.get("card_lines")
                            and k == 0 and seg_t0 - slow_state[0] >= SLOWMO_EVERY):
                        slow = SLOWMO
                        slow_state[0] = seg_t0

                    broll_cut(src, start, cd, bp,
                              caption=cap if (k == 0 and not photo) else None,
                              zoom=zoom, slow=slow)
                    parts.append(bp)
                if ov_kind:
                    try:
                        ov = make_overlay_png(ov_kind, para, sec, i)
                        first_d = ffdur(parts[0])
                        ov["at"] = (0.8 if ov_kind == "lower3"
                                    else max(0.9, min(first_d - 1.2, first_d * 0.4)))
                        tmp = parts[0].replace(".mp4", "_ov.mp4")
                        apply_overlay(parts[0], ov, tmp, i)
                        parts[0] = tmp
                    except Exception as e:
                        print(f"[assemble] overlay skipped ({e})")
                lst = os.path.join(seg_dir, f"b_{i:04d}.txt")
                with open(lst, "w") as f:
                    f.write("\n".join(f"file '{p}'" for p in parts) + "\n")
                run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                     "-i", lst, "-c", "copy", seg])
            elif fresh:
                card_segment(card, dur, i, seg)   # no-broll fallback only
        if GFX and fresh:
            try:
                GFX.burn(seg, i, PRESET, CRF_CUT, FPS)
            except Exception as e:
                print(f"[assemble] grafik bindirilemedi ({i}: {e})", flush=True)
        if i % 10 == 0:
            print(f"[assemble] segment {i+1}/{n}", flush=True)

    outro_files, OUTRO_D = make_outro(seg_dir)
    concat += [f"file '{p}'" for p in outro_files]

    listfile = os.path.join(seg_dir, "concat.txt")
    with open(listfile, "w") as f:
        f.write("\n".join(concat) + "\n")
    silent = os.path.join(BASE, "work", "video_noaudio.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", listfile, "-c", "copy", silent])

    # ---------- audio mix: narration (+gain) + sparse SFX + music bed ----------
    total = tm["total"] + INTRO_D + OUTRO_D
    narration = os.path.join(BASE, "work", "narration.wav")
    mixed_path = os.path.join(BASE, "work", "narration_sfx.wav")
    try:
        from pydub import AudioSegment
        # The owner's spec was narration +12 dB, music -18.5 dB — i.e. the two
        # sit 30.5 dB apart. Those numbers were set when narration came from the
        # quiet offline voice. ElevenLabs output already peaks near 0 dBFS, so
        # adding 12 dB on top clipped it and the result crackled. So: normalise
        # the narration to a safe peak, then place the music the same 30.5 dB
        # below it. The balance the owner asked for is preserved; the clipping
        # is not.
        narr = AudioSegment.from_wav(narration)
        head = NARR_PEAK - narr.max_dBFS
        print(f"[assemble] narration peak {narr.max_dBFS:.1f} dBFS "
              f"-> {NARR_PEAK:.1f} dBFS ({head:+.1f} dB)")
        narr = narr.apply_gain(head)
        mix = (AudioSegment.silent(duration=int(INTRO_D * 1000)) + narr +
               AudioSegment.silent(duration=int(OUTRO_D * 1000)))

        # transition SFX disabled (owner preference)

        # background music bed from owner's library
        tracks = media_lib("music", ("*.mp3", "*.wav", "*.m4a", "*.MP3", "*.WAV"))
        if tracks:
            rng.shuffle(tracks)
            bed = AudioSegment.silent(duration=0)
            ti = 0
            while len(bed) < total * 1000 + 2000:
                try:
                    bed += AudioSegment.from_file(tracks[ti % len(tracks)])
                except Exception as e:
                    print(f"[assemble] music track skipped: {e}")
                ti += 1
                if ti > 50:
                    break
            bed = bed[:int(total * 1000)]
            rel = MUSIC_GAIN - NARR_GAIN          # -30.5 dB under the narration
            bed = bed.apply_gain(NARR_PEAK + rel - bed.max_dBFS)
            bed = bed.fade_in(2500).fade_out(3500)
            mix = mix.overlay(bed)

        # A room tone under everything — crowd, distant whistles, stadium air.
        # It is mixed far below the voice on purpose: you should not be able
        # to point at it, you should only notice its absence.
        amb = media_lib("ambient", ("*.mp3", "*.wav", "*.m4a", "*.MP3", "*.WAV"))
        if amb:
            rng.shuffle(amb)
            room = AudioSegment.silent(duration=0)
            ai = 0
            while len(room) < total * 1000 + 2000 and ai < 40:
                try:
                    room += AudioSegment.from_file(amb[ai % len(amb)])
                except Exception as e:
                    print(f"[assemble] ambient track skipped: {e}")
                ai += 1
            room = room[:int(total * 1000)]
            if len(room) > 1000:
                room = room.apply_gain(NARR_PEAK - AMBIENT_UNDER - room.max_dBFS)
                room = room.fade_in(3000).fade_out(4000)
                mix = mix.overlay(room)
                print(f"[assemble] ambient bed: {len(amb)} files, "
                      f"{AMBIENT_UNDER:.0f} dB under narration")
            print(f"[assemble] music bed: {ti} track loops, "
                  f"{rel:.1f} dB under narration ({bed.max_dBFS:.1f} dBFS)")
        else:
            print("[assemble] no music library — narration only")
        mix.export(mixed_path, format="wav")
    except Exception as e:
        print(f"[assemble] audio mix fallback ({e})")
        mixed_path = narration

    final = os.path.join(BASE, "work", "final.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-i", silent, "-i", mixed_path,
         "-map", "0:v", "-map", "1:a",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
         "-movflags", "+faststart", "-shortest", final])
    print(f"[assemble] DONE -> work/final.mp4 ({ffdur(final)/60:.1f} min)")

if __name__ == "__main__":
    main()
