#!/usr/bin/env python3
"""
gfx.py — yayin grafikleri (motion graphics) katmani.

Ne yapar
  Anlatimi okur ve videonun icerigine ozel grafikler cikarir:
    title   videonun basligi, ilk saniyelerde
    player  bir oyuncunun adi ilk gectiginde isim bandi (ad, mevki, takim)
    stat    anlatimda soylenen bir rakam ("827 rushing yards") buyuk sayi karti
    score   anlatimda gecen mac skoru ("27-24") ve yaninda anilan takimlar
    punch   align.py'nin sectigi vurucu cumle
  "placement": "vary" iken grafikler her videoda baska kosede/yukseklikte
  cikar (sol-sag, alt-ust); sira videonun basligindan turetilir, yani ayni
  kanalin iki videosu bile ayni dizilimi vermez.
  Hepsi anlatimdaki kelimenin soylendigi ana oturur. Rakamlar ve isimler
  yalnizca seslendirmede gercekten gecenlerden alinir; uydurma veri yok.

Nasil cizer
  Butun grafikler Remotion'da TEK seferde, seffaf bir PNG dizisi olarak
  (1920x480'lik bant) cizilir; sonra ffmpeg her grafigi ait oldugu paragraf
  parcasinin ustune bindirir. Videonun tamami tarayicidan gecmez.

Kanal kimligi
  channel.json -> "gfx": {...}. Her kanalin ailesi (family), yazi tipi, giris
  hareketi, tarafi ve egimi farklidir; ayni kod, kanal basina baska gorunum.

Kapatmak icin: channel.json "gfx": {"on": false}  ya da depo degiskeni GFX=0.
Hata olursa video grafiksiz devam eder; bu dosya kurguyu asla durdurmaz.
"""
import json, os, random, re, shutil, subprocess, sys, unicodedata, zlib

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.join(BASE, "remotion")
WORK = os.path.join(BASE, "work", "gfx")
ASSETS = os.path.join(BASE, "assets")
BAND_H = 480

DEFAULT = {
    "on": True,
    "family": "slab",        # slab | glass | paper | outline | split | tape
    "font": "anton",         # anton | archivo | oswald | inter
    "side": "left",          # left | right
    "motion": "slide",       # slide | wipe | rise | snap
    "skew": -12,             # slab ailesinde kenar egimi (derece)
    "radius": 0,             # kose yuvarlakligi (px)
    "margin": 90,            # yan bosluk (px)
    "lift": 70,              # bandin alt kenardan yuksekligi (px)
    "stat_flip": False,      # sayi kartlari karsi tarafta ciksin
    "every": 24,             # iki grafik arasi en az sure (sn)
    "kinds": ["title", "player", "stat", "score", "punch"],
    "placement": "vary",     # vary: her grafik baska kosede | fixed: hep ayni yer
    "max_seconds": 150,      # bir videoda toplam grafik suresi ust siniri
    "dur": {"title": 5.0, "player": 4.2, "stat": 3.8, "score": 4.4,
            "punch": 3.6},
    "player_gap": 900,       # ayni oyuncunun bandi tekrar gelmeden once (sn)
}

FONT_FILE = {"anton": "Anton-Regular.ttf", "archivo": "ArchivoBlack.ttf",
             "oswald": "Oswald-Var.ttf", "inter": "Inter-Var.ttf"}
FONT_AXES = {"oswald": [700], "inter": [28, 900]}
# genislik olcumu icin harf araligi (px, 100 punto basina)
FONT_TRACK = {"anton": 1.0, "archivo": 0.0, "oswald": 1.0, "inter": -1.0}

POS = {"QB": "QUARTERBACK", "RB": "RUNNING BACK", "HB": "RUNNING BACK",
       "FB": "FULLBACK", "WR": "WIDE RECEIVER", "TE": "TIGHT END",
       "OL": "OFFENSIVE LINE", "OT": "OFFENSIVE TACKLE", "T": "OFFENSIVE TACKLE",
       "OG": "GUARD", "G": "GUARD", "C": "CENTER", "DL": "DEFENSIVE LINE",
       "DE": "DEFENSIVE END", "DT": "DEFENSIVE TACKLE", "NT": "NOSE TACKLE",
       "EDGE": "EDGE RUSHER", "LB": "LINEBACKER", "ILB": "LINEBACKER",
       "OLB": "LINEBACKER", "MLB": "LINEBACKER", "CB": "CORNERBACK",
       "S": "SAFETY", "FS": "SAFETY", "SS": "SAFETY", "DB": "DEFENSIVE BACK",
       "K": "KICKER", "PK": "KICKER", "P": "PUNTER", "LS": "LONG SNAPPER",
       "PG": "POINT GUARD", "SG": "SHOOTING GUARD", "SF": "SMALL FORWARD",
       "PF": "POWER FORWARD", "F": "FORWARD", "HC": "HEAD COACH"}
NBA_POS = {"G": "GUARD", "C": "CENTER", "F": "FORWARD"}

UNITS = {"yards", "touchdowns", "tds", "interceptions", "picks", "sacks",
         "tackles", "receptions", "catches", "carries", "completions",
         "targets", "points", "snaps", "wins", "losses", "turnovers",
         "fumbles", "pressures", "starts", "rebounds", "assists", "steals",
         "blocks", "threes"}
ADJ_STOP = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "his",
            "their", "more", "than", "with", "per", "or", "at", "by", "this",
            "that", "those", "these", "just", "only", "over", "about"}
MONEY_NOUN = {"contract", "deal", "extension", "guaranteed", "guarantees",
              "bonus", "salary", "cap"}
# tek basina soyadi olarak eslestirilmeyecek, gunluk dilde de gecen kelimeler
COMMON = {"love", "hall", "hill", "fields", "ward", "bush", "white", "brown",
          "green", "young", "king", "rice", "moore", "little", "long", "price",
          "day", "best", "good", "rush", "cook", "walker", "carter", "bell",
          "wise", "rich", "strong", "may", "will", "banks", "stone", "west",
          "north", "south", "east", "field", "street", "house", "mason",
          "judge", "chase", "hunter", "fox", "wolf", "lamb", "sample", "cross"}
SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v"}

NFL_TEAMS = ["cardinals", "falcons", "ravens", "bills", "panthers", "bears",
             "bengals", "browns", "cowboys", "broncos", "lions", "packers",
             "texans", "colts", "jaguars", "chiefs", "raiders", "chargers",
             "rams", "dolphins", "vikings", "patriots", "saints", "giants",
             "jets", "eagles", "steelers", "49ers", "niners", "seahawks",
             "buccaneers", "bucs", "titans", "commanders"]
NBA_TEAMS = ["hawks", "celtics", "nets", "hornets", "bulls", "cavaliers",
             "cavs", "mavericks", "mavs", "nuggets", "pistons", "warriors",
             "rockets", "pacers", "clippers", "lakers", "grizzlies", "heat",
             "bucks", "timberwolves", "wolves", "pelicans", "knicks",
             "thunder", "magic", "76ers", "sixers", "suns", "blazers",
             "kings", "spurs", "raptors", "jazz", "wizards"]
TEAM_SHOW = {"niners": "49ERS", "bucs": "BUCCANEERS", "cavs": "CAVALIERS",
             "mavs": "MAVERICKS", "wolves": "TIMBERWOLVES", "sixers": "76ERS"}
SCORE_CTX = {"win", "wins", "won", "winning", "victory", "beat", "beats",
             "beating", "defeat", "defeated", "loss", "lost", "losing",
             "fell", "final", "score", "scored", "lead", "led", "leading",
             "trailed", "trailing", "blowout", "thriller", "overtime",
             "game", "halftime", "comeback", "upset", "rout", "routed"}
RECORD_CTX = {"record", "start", "season", "stretch", "run", "streak"}

ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
        "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
        "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}


def _cfg():
    cfg = dict(DEFAULT)
    try:
        import channel as CH
        user = CH.get("gfx", None)
        if isinstance(user, dict):
            for k, v in user.items():
                if k == "dur" and isinstance(v, dict):
                    cfg["dur"] = {**DEFAULT["dur"], **v}
                else:
                    cfg[k] = v
        elif user is False:
            cfg["on"] = False
        elif user is None:
            cfg["on"] = False          # channel.json'da "gfx" yoksa kapali
        cfg["_ch"] = CH
    except Exception:
        cfg["on"] = False
    env = os.environ.get("GFX", "")
    if env != "":
        cfg["on"] = env.lower() not in ("0", "false", "no", "off")
    return cfg


def _ascii(s):
    return "".join(c for c in unicodedata.normalize("NFKD", str(s))
                   if not unicodedata.combining(c))


def _norm(tok):
    t = _ascii(tok).lower().replace("’", "'")
    t = re.sub(r"'s$", "", t)
    return re.sub(r"[^a-z0-9]", "", t)


# ------------------------------------------------------------------ olcum
_FONTS = {}

def _font(name, size):
    from PIL import ImageFont
    key = (name, int(size))
    if key not in _FONTS:
        f = ImageFont.truetype(os.path.join(ASSETS, FONT_FILE[name]), int(size))
        if name in FONT_AXES:
            try:
                f.set_variation_by_axes(FONT_AXES[name])
            except Exception:
                pass
        _FONTS[key] = f
    return _FONTS[key]


def _width(text, name, size):
    try:
        w = _font(name, size).getlength(text)
    except Exception:
        w = len(text) * size * 0.52
    return w * 1.04 + len(text) * FONT_TRACK.get(name, 0) * size / 100.0


def _wrap(words, n):
    """Kelimeleri n satira, satirlar olabildigince esit olacak sekilde bol."""
    if n <= 1 or len(words) <= 1:
        return [" ".join(words)]
    total = sum(len(w) + 1 for w in words)
    target, lines, cur, acc = total / n, [], [], 0
    for i, w in enumerate(words):
        left = len(words) - i
        need = n - len(lines)
        if cur and (acc + len(w) / 2.0 > target or left < need) \
                and len(lines) < n - 1:
            lines.append(" ".join(cur))
            cur, acc = [], 0
        cur.append(w)
        acc += len(w) + 1
    if cur:
        lines.append(" ".join(cur))
    return lines


def _fit(text, font, size, min_size, max_w, max_lines):
    """(satirlar, punto): once az satir, sigmazsa satir ekle, sonra kucult."""
    words = str(text).split()
    if not words:
        return [""], size
    best = None
    for n in range(1, max_lines + 1):
        lines = _wrap(words, n)
        widest = max(_width(l, font, size) for l in lines)
        if widest <= max_w:
            return lines, size
        best = (lines, widest)
    lines, widest = best
    s = max(min_size, int(size * max_w / widest))
    return lines, s


def _clean(text, limit=110):
    t = str(text).replace("’", "'").replace("‘", "'")
    t = t.replace("“", '"').replace("”", '"').replace("—", "-")
    t = re.sub(r"\s+", " ", t).strip().upper()
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return t


# ------------------------------------------------------------------ oyuncular
def _player_index(ch):
    """(full, sur): 'ad soyad' -> kayit, tekil 'soyad' -> kayit."""
    team = str(ch.get("team", "") or "")
    league = str(ch.get("league", "") or "")
    roles = {(_pk(k)): str(v) for k, v in (ch.get("roles", {}) or {}).items()}
    raw = {}
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "players.json"), encoding="utf-8") as f:
            raw = (json.load(f) or {}).get("players") or {}
    except Exception:
        raw = {}
    full, home = {}, {}
    for k, v in raw.items():
        if league and v.get("league") and v.get("league") != league:
            continue
        key = _pk(v.get("name") or k)
        if len(key.split()) < 2:
            continue
        rec = {"name": v.get("name") or k, "team": v.get("team", ""),
               "pos": v.get("pos", ""), "league": v.get("league", league)}
        if key not in full or rec["team"] == team:
            full[key] = rec
        if rec["team"] == team:
            home[key] = rec
    for name in ch.get("roster", []) or []:
        key = _pk(name)
        if len(key.split()) < 2:
            continue
        rec = full.get(key)
        if not rec or rec.get("team") != team:
            rec = {"name": name, "team": team,
                   "pos": (rec or {}).get("pos", "") if rec else "",
                   "league": league}
            if rec["pos"] and full.get(key, {}).get("team") != team:
                rec["pos"] = ""       # baska takimdaki adasin mevkisi sayilmaz
        rec = dict(rec)
        if key in roles:
            rec["role"] = roles[key]
        full[key] = rec
        home[key] = rec
    for key, role in roles.items():
        if key not in full and len(key.split()) >= 2:
            nm = " ".join(w.capitalize() for w in key.split())
            full[key] = home[key] = {"name": nm, "team": team, "pos": "",
                                     "league": league, "role": role}
    # soyadi: yalnizca kanalin kendi takiminda tekse
    count = {}
    for key in home:
        w = [x for x in key.split() if x not in SUFFIX]
        count.setdefault(w[-1], []).append(key)
    sur = {s: home[ks[0]] for s, ks in count.items()
           if len(ks) == 1 and len(s) >= 4 and s not in COMMON}
    return full, sur


def _pk(name):
    return " ".join(w for w in re.split(r"[^a-z']+", _ascii(name).lower()) if w)


def _role_line(rec):
    if rec.get("role"):
        base = str(rec["role"]).upper()
        return f"{base} · {rec['team'].upper()}" if rec.get("team") else base
    pos = str(rec.get("pos", "")).upper().strip()
    table = dict(POS)
    if str(rec.get("league", "")).upper() == "NBA":
        table.update(NBA_POS)
    label = table.get(pos, "")
    team = str(rec.get("team", "")).upper()
    if label and team:
        return f"{label} · {team}"
    return label or team


def _find_players(words, full, sur):
    """[(t, kayit)] — anlatimdaki her isim gecisi."""
    toks = [_norm(w) for _t, w in words]
    hits, i, n = [], 0, len(toks)
    while i < n:
        got = None
        for span in (3, 2):
            if i + span <= n:
                key = " ".join(toks[i:i + span])
                if key in full:
                    got = (full[key], span)
                    break
        if not got and toks[i] in sur and str(words[i][1])[:1].isupper():
            got = (sur[toks[i]], 1)
        if got:
            hits.append((float(words[i][0]), got[0]))
            i += got[1]
        else:
            i += 1
    return hits


# ------------------------------------------------------------------ rakamlar
def _num_at(words, i):
    """i. kelimeden baslayan sayi: (deger, kac kelime, para_mi) ya da None."""
    raw = str(words[i][1]).strip().rstrip(".,;:!?")
    money = raw.startswith("$")
    m = re.fullmatch(r"\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?", raw)
    if m:
        val = float((m.group(1).replace(",", "")) + (m.group(2) or ""))
        return val, 1, money
    # yaziyla: "six thousand eight hundred forty-three", "two point seven"
    total, cur, used, seen, j = 0, 0, 0, False, i
    while j < len(words):
        w = _ascii(str(words[j][1])).lower().strip(".,;:!?")
        parts = [p for p in w.split("-") if p]
        ok = True
        tmp_total, tmp_cur = total, cur
        for p in parts:
            if p in ONES:
                tmp_cur += ONES[p]
            elif p in TENS:
                tmp_cur += TENS[p]
            elif p == "hundred" and tmp_cur:
                tmp_cur *= 100
            elif p == "thousand" and tmp_cur:
                tmp_total += tmp_cur * 1000
                tmp_cur = 0
            elif p == "and" and seen and len(parts) == 1:
                pass
            else:
                ok = False
                break
        if not ok:
            break
        if w == "and" and not seen:
            break
        total, cur = tmp_total, tmp_cur
        seen = seen or w != "and"
        used += 1
        j += 1
    if not seen:
        return None
    val = float(total + cur)
    # ondalik: "two point seven"
    if j + 1 < len(words) and _norm(words[j][1]) == "point":
        d = _ascii(str(words[j + 1][1])).lower().strip(".,;:!?")
        if d in ONES and ONES[d] < 10:
            val += ONES[d] / 10.0
            used += 2
    return val, used, False


def _fmt_num(val):
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}", 0
    return f"{val:,.1f}", 1


def _find_stats(words):
    """[(t, deger_metni, etiket, sayi, ondalik, onek, sonek)]"""
    out, i, n = [], 0, len(words)
    while i < n:
        got = _num_at(words, i)
        if not got:
            i += 1
            continue
        val, used, money = got
        j = i + used
        nxt = [_norm(words[k][1]) for k in range(j, min(n, j + 4))]
        hit = None
        if nxt and nxt[0] in ("million", "billion") and (money or True):
            noun = next((w for w in nxt[1:3] if w in MONEY_NOUN), None)
            if noun and (money or val >= 1):
                suf = "M" if nxt[0] == "million" else "B"
                txt, dec = _fmt_num(val)
                label = {"guaranteed": "GUARANTEED", "guarantees": "GUARANTEED",
                         "cap": "CAP SPACE"}.get(noun, noun.upper())
                hit = (float(words[i][0]), f"${txt}{suf}", label, val, dec,
                       "$", suf)
        else:
            for k, w in enumerate(nxt[:3]):
                if w in UNITS:
                    adj = nxt[:k]
                    if any((a in ADJ_STOP or not a.isalpha() or a in ONES
                            or a in TENS or len(a) < 3
                            or a in ("point", "yard", "hundred", "thousand"))
                           for a in adj):
                        break
                    per = ""
                    if j + k + 2 < n and _norm(words[j + k + 1][1]) == "per":
                        tail = _norm(words[j + k + 2][1])
                        if tail.isalpha() and 2 < len(tail) < 12:
                            per = " PER " + tail.upper()
                    small = val < 100 and w in ("yards", "points", "snaps")
                    if val < 2 or (small and not adj and not per):
                        break
                    if 1900 <= val <= 2100 and not adj:
                        break
                    unit = {"tds": "TOUCHDOWNS", "picks": "INTERCEPTIONS",
                            "threes": "THREE-POINTERS"}.get(w, w.upper())
                    txt, dec = _fmt_num(val)
                    hit = (float(words[i][0]), txt,
                           " ".join([a.upper() for a in adj] + [unit]) + per,
                           val, dec, "", "")
                    break
        if hit:
            out.append(hit)
        i = j if used else i + 1
    return out


def _find_scores(words, league, home):
    """[(t, 'A-B', alt_satir)] — anlatimda gecen mac skorlari.

    Skoru kimin attigini cumleden kestirmek yanlis sonuc gosterme riski
    tasir; o yuzden kart tarafsizdir: skor soylendigi sirayla, altinda
    cumlede gecen takimlar.
    """
    nba = str(league).upper() == "NBA"
    teams = set(NBA_TEAMS if nba else NFL_TEAMS)
    lo, hi = (60, 190) if nba else (0, 80)
    out, n, i = [], len(words), 0
    toks = [_norm(w) for _t, w in words]
    while i < n:
        a = b = None
        used = 0
        raw = str(words[i][1]).strip().rstrip(".,;:!?")
        m = re.fullmatch(r"(\d{1,3})\s?[-\u2013\u2014]\s?(\d{1,3})", raw)
        if m:
            a, b, used = int(m.group(1)), int(m.group(2)), 1
        else:
            g = _num_at(words, i)
            if g and not g[2] and g[0] == int(g[0]):
                j = i + g[1]
                if j + 1 < n and toks[j] == "to":
                    h = _num_at(words, j + 1)
                    if h and not h[2] and h[0] == int(h[0]):
                        a, b, used = int(g[0]), int(h[0]), g[1] + 1 + h[1]
        if a is None:
            i += 1
            continue
        w0, w1 = max(0, i - 14), min(n, i + used + 10)
        ctx = set(toks[w0:w1])
        near = set(toks[max(0, i - 4):min(n, i + used + 4)])
        ok = (lo <= a <= hi and lo <= b <= hi and a != b
              and not (near & RECORD_CTX))
        if ok and not nba:
            ok = max(a, b) >= 13 and bool(ctx & SCORE_CTX)
        if ok and nba:
            ok = bool(ctx & SCORE_CTX) or bool(ctx & teams)
        if ok:
            found = []
            for k in sorted(range(w0, w1), key=lambda k: abs(k - i)):
                t = toks[k]
                if t in teams:
                    nm = TEAM_SHOW.get(t, t.upper())
                    if nm not in found:
                        found.append(nm)
            hm = str(home or "").upper()
            if hm and hm in found:
                found.remove(hm)
                pair = [hm] + found[:1]
            elif hm and len(found) == 1 and not nba and hm.lower() in teams:
                pair = [hm, found[0]]
            else:
                pair = found[:2]
            sub = " vs ".join(pair) if len(pair) == 2 else "FINAL SCORE"
            out.append((float(words[i][0]), f"{a}\u2013{b}", sub))
        i += max(1, used)
    return out


# ------------------------------------------------------------------ plan
class Gfx:
    def __init__(self, cfg, by_para, frames_dir, fps):
        self.cfg, self.by_para = cfg, by_para
        self.dir, self.fps = frames_dir, fps
        lift = int(cfg.get("lift", 70))
        self.y = {"low": 1080 - BAND_H - lift, "high": max(0, lift // 2)}

    def count(self):
        return sum(len(v) for v in self.by_para.values())

    def burn(self, seg, idx, preset="fast", crf="20", fps=None):
        """Bu paragrafin grafiklerini hazir parcanin ustune bindir."""
        items = self.by_para.get(idx)
        if not items or not os.path.exists(seg):
            return False
        fps = fps or self.fps
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", seg]
        fc, last = [], "0:v"
        for k, it in enumerate(items, 1):
            cmd += ["-framerate", str(fps), "-start_number", str(it["f0"]),
                    "-t", f"{it['n'] / fps:.4f}",
                    "-i", os.path.join(self.dir, "f_%05d.png")]
            fc.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS+{it['at']:.3f}/TB[g{k}]")
            fc.append(f"[{last}][g{k}]overlay=0:{self.y[it.get('band', 'low')]}:eof_action=pass:"
                      f"format=auto[v{k}]")
            last = f"v{k}"
        fc.append(f"[{last}]format=yuv420p[vo]")
        tmp = seg[:-4] + "_gfx.mp4"
        cmd += ["-filter_complex", ";".join(fc), "-map", "[vo]",
                "-r", str(fps), "-c:v", "libx264", "-preset", str(preset),
                "-crf", str(crf), "-x264-params", "aq-mode=3:psy-rd=1.0",
                "-pix_fmt", "yuv420p", "-an", tmp]
        # Bir parcanin bindirmesi birkac saniye surer; takilirsa video
        # durmasin, bu parca grafiksiz kalsin (assemble hatayi yazip gecer).
        # Normalde 10-30 sn. Bir kez takilan videoda (17 Aralik Knicks) her
        # bindirme takiliyor: ilk takilmada bu videonun kalan grafikleri
        # kapatilir, video grafiksiz ama zamaninda biter.
        lim = max(120, int(10 * (items[-1]["at"] + items[-1]["n"] / fps)))
        try:
            subprocess.run(cmd, check=True, timeout=lim)
        except subprocess.TimeoutExpired:
            if os.path.exists(tmp):
                os.remove(tmp)
            self.by_para = {}  # takildi
            raise RuntimeError(f"bindirme {lim} sn icinde bitmedi; bu videoda "
                               f"kalan grafikler kapatildi")
        if os.path.getsize(tmp) < 5000:
            os.remove(tmp)
            raise RuntimeError("bos cikti")
        os.replace(tmp, seg)
        return True


def plan(script, tm, paras, cfg, fps):
    """Hangi grafik, hangi paragrafta, kacinci saniyede. Cizim yapmaz."""
    ch = cfg.get("_ch")
    chd = ch.CFG if ch else {}
    kinds = list(cfg.get("kinds") or [])
    font = cfg.get("font", "anton")
    if font not in FONT_FILE:
        font = "anton"
    dur = cfg["dur"]
    every = float(cfg.get("every", 24))
    items = tm.get("items", [])
    if not items:
        return []

    def words_of(it, para):
        ws = it.get("words")
        if ws:
            return [(float(a), str(b)) for a, b in ws]
        text = str(para.get("text", "")).split()
        st, du = float(it.get("start", 0)), float(it.get("dur", 0)) or 1.0
        step = du / max(1, len(text))
        return [(st + k * step, w) for k, w in enumerate(text)]

    cands = []                               # (oncelik, t, idx, kind, veri)
    full, sur = ({}, {})
    if "player" in kinds:
        try:
            full, sur = _player_index(chd)
        except Exception as e:
            print(f"[gfx] oyuncu dizini kurulamadi ({e})", flush=True)
    last_seen = {}
    for it in items:
        i = it["idx"]
        if i >= len(paras):
            continue
        para = paras[i][2]
        ws = words_of(it, para)
        if "score" in kinds:
            try:
                for t, txt, sub in _find_scores(ws, chd.get("league", ""),
                                                chd.get("nickname", "")):
                    cands.append((-1, t, i, "score", {"value": txt, "sub": sub}))
            except Exception as e:
                print(f"[gfx] skor taramasi atlandi ({e})", flush=True)
        if "stat" in kinds:
            for t, txt, label, val, dec, pre, suf in _find_stats(ws):
                cands.append((0, t, i, "stat", {"value": txt, "label": label,
                              "num": val, "dec": dec, "pre": pre, "suf": suf}))
        if "player" in kinds and full:
            for t, rec in _find_players(ws, full, sur):
                key = rec["name"]
                if t - last_seen.get(key, -1e9) < float(cfg.get("player_gap", 900)):
                    continue
                role = _role_line(rec)
                if not role:
                    continue
                last_seen[key] = t
                cands.append((1, t, i, "player", {"name": rec["name"],
                                                  "role": role}))
        if "punch" in kinds and str(para.get("card_title", "")).strip():
            phrase = str(para["card_title"]).strip()
            first = _norm(phrase.split()[0]) if phrase.split() else ""
            t = next((a for a, w in ws if _norm(w) == first),
                     float(it["start"]) + 0.5)
            cands.append((2, t, i, "punch", {"text": phrase}))

    # Her videonun kendi zari: baslik + kanal adindan turer, ayni video
    # yeniden kurulursa ayni dizilim cikar, baska videoda baska.
    rng = random.Random(zlib.crc32((str(script.get("title", "")) + "|" +
                                    str(chd.get("name", "")) + "|" +
                                    str(len(items))).encode("utf-8")))
    vary = str(cfg.get("placement", "vary")).lower() != "fixed"
    if vary:
        every *= rng.uniform(0.85, 1.25)
    chosen = []
    if "title" in kinds and str(script.get("title", "")).strip():
        first = items[0]
        chosen.append((float(first["start"]) +
                       (rng.uniform(0.5, 2.2) if vary else 0.6),
                       first["idx"], "title",
                       {"text": str(script["title"]).strip()}))

    by_idx = {it["idx"]: it for it in items}
    budget = float(cfg.get("max_seconds", 150))

    def free(t, d):
        for (t2, _i2, k2, _d2) in chosen:
            d2 = dur.get(k2, 4.0)
            if t < t2 + d2 + every and t2 < t + d + every:
                return False
        return True

    # once rakamlar, sonra isimler, sonra vurucu cumleler; her biri zaman sirasiyla
    for prio in (-1, 0, 1, 2):
        for (p, t, i, kind, data) in sorted(c for c in cands if c[0] == prio):
            d = dur.get(kind, 4.0)
            if sum(dur.get(k, 4.0) for _t, _i, k, _d in chosen) + d > budget:
                break
            if free(t, d):
                chosen.append((t, i, kind, data))
    chosen.sort(key=lambda c: c[0])

    out = []
    home_side = "right" if cfg.get("side") == "right" else "left"
    spots = [(s, b) for s in ("left", "right") for b in ("low", "high")]
    prev_spot = None
    for (t, i, kind, data) in chosen:
        it = by_idx[i]
        seg_d = float(it["dur"])
        d = dur.get(kind, 4.0)
        local = max(0.1, t - float(it["start"]) - 0.15)
        if local + d > seg_d - 0.15:
            if seg_d >= d + 0.4:
                local = seg_d - d - 0.15
            elif seg_d - 0.3 >= 2.6:
                local, d = 0.12, seg_d - 0.3
            else:
                continue
        rec = {"kind": kind, "idx": i, "at": round(local, 3),
               "n": max(24, int(round(d * fps)))}
        if vary:
            spot = rng.choice([s for s in spots if s != prev_spot])
            prev_spot = spot
            rec["band"] = spot[1]
            rec["flip"] = spot[0] != home_side
        else:
            rec["band"] = "low"
            rec["flip"] = (kind in ("stat", "score")
                           and bool(cfg.get("stat_flip", False)))
        if kind == "title":
            lines, size = _fit(_clean(data["text"], 120), font, 82, 50, 1480, 3)
            rec.update(kicker=str(chd.get("name", "")).upper(), lines=lines,
                       size=size)
        elif kind == "punch":
            lines, size = _fit(_clean(data["text"], 70), font, 96, 56, 1400, 2)
            rec.update(lines=lines, size=size)
        elif kind == "player":
            lines, size = _fit(_clean(data["name"], 40), font, 92, 56, 1100, 1)
            rec.update(lines=lines, size=size, sub=data["role"], subSize=34)
        elif kind == "score":
            lines, size = _fit(data["value"], font, 176, 110, 760, 1)
            rec.update(lines=lines, size=size, sub=data["sub"], subSize=42)
        else:
            lines, size = _fit(data["value"], font, 176, 110, 760, 1)
            rec.update(lines=lines, size=size, sub=data["label"], subSize=42,
                       num=data["num"], decimals=data["dec"],
                       prefix=data["pre"], suffix=data["suf"])
        out.append(rec)
    return out


# ------------------------------------------------------------------ cizim
PKG = {
 "package.json": '{\n  "name": "ktl-remotion",\n  "private": true,\n  "version": "1.0.0",\n  "dependencies": {\n    "@remotion/cli": "4.0.512",\n    "react": "19.0.0",\n    "react-dom": "19.0.0",\n    "remotion": "4.0.512"\n  },\n  "devDependencies": { "@types/react": "19.0.0", "typescript": "5.6.3" }\n}\n',
 "tsconfig.json": '{\n  "compilerOptions": {\n    "target": "ES2018",\n    "module": "ESNext",\n    "jsx": "react-jsx",\n    "strict": true,\n    "moduleResolution": "bundler",\n    "noEmit": true,\n    "esModuleInterop": true,\n    "skipLibCheck": true,\n    "lib": ["DOM", "ES2018"]\n  },\n  "include": ["src"]\n}\n',
}


def _ensure_remotion():
    """Remotion kurulu degilse kur. Is akisinda ayri bir adim olmasa da calisir."""
    if os.path.isdir(os.path.join(ROOT, "node_modules", "remotion")):
        return
    setup = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "remotion_setup.py")
    if os.path.exists(setup):
        subprocess.run([sys.executable, setup], check=True, timeout=900)
    else:
        os.makedirs(ROOT, exist_ok=True)
        for rel, text in PKG.items():
            with open(os.path.join(ROOT, rel), "w") as f:
                f.write(text)
        print("[gfx] remotion kuruluyor (npm install) …", flush=True)
        subprocess.run(["npm", "install", "--no-audit", "--no-fund",
                        "--loglevel=error"], cwd=ROOT, check=True, timeout=900)
    if not os.path.isdir(os.path.join(ROOT, "node_modules", "remotion")):
        raise RuntimeError("remotion kurulamadi")


def _chrome():
    c = os.environ.get("REMOTION_CHROME", "")
    if c and os.path.exists(c):
        return c
    for c in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"):
        if os.path.exists(c):
            return c
    try:                       # Remotion kendi tarayicisini indirsin
        subprocess.run(["npx", "--yes", "remotion", "browser", "ensure"],
                       cwd=ROOT, check=False, timeout=600)
    except Exception:
        pass
    return ""


def _write_project():
    _ensure_remotion()
    src = os.path.join(ROOT, "src")
    os.makedirs(src, exist_ok=True)
    for rel, text in TSX.items():
        with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
            f.write(text)
    pub = os.path.join(ROOT, "public")
    os.makedirs(pub, exist_ok=True)
    for fn in FONT_FILE.values():
        a = os.path.join(ASSETS, fn)
        if os.path.exists(a):
            shutil.copy(a, os.path.join(pub, fn))
        elif fn == "Anton-Regular.ttf":
            raise FileNotFoundError(f"assets/{fn} yok")


def render(recs, cfg, fps):
    """Butun grafikleri tek Remotion kosusunda PNG dizisi olarak ciz."""
    _write_project()
    if os.path.isdir(WORK):
        shutil.rmtree(WORK, ignore_errors=True)
    raw = os.path.join(WORK, "raw")
    os.makedirs(raw, exist_ok=True)
    ch = cfg.get("_ch")
    pal = (ch.get("palette", {}) if ch else {}) or {}
    f0 = 0
    for r in recs:
        r["f0"] = f0
        f0 += r["n"]
    props = {
        "total": f0,
        "style": {k: cfg.get(k) for k in ("family", "font", "side", "motion",
                                           "skew", "radius", "margin")},
        "palette": {"primary": list(pal.get("primary", (245, 132, 38))),
                    "secondary": list(pal.get("secondary", (0, 122, 200))),
                    "ink": list(pal.get("ink", (10, 16, 38)))},
        "items": [{"kind": r["kind"], "from": r["f0"], "dur": r["n"],
                   "kicker": r.get("kicker", ""), "lines": r["lines"],
                   "size": r["size"], "sub": r.get("sub", ""),
                   "subSize": r.get("subSize", 34), "num": r.get("num"),
                   "decimals": r.get("decimals", 0),
                   "prefix": r.get("prefix", ""), "suffix": r.get("suffix", ""),
                   "flip": r.get("flip", False)} for r in recs],
    }
    pp = os.path.join(WORK, "props.json")
    with open(pp, "w", encoding="utf-8") as f:
        json.dump(props, f, ensure_ascii=False)
    conc = os.environ.get("GFX_CONCURRENCY", str(max(2, os.cpu_count() or 2)))
    cmd = ["npx", "remotion", "render", "src/gfx-index.ts", "Gfx", raw,
           "--sequence", "--image-format=png", f"--props={pp}",
           f"--concurrency={conc}", "--log=error"]
    chrome = _chrome()
    if chrome:
        cmd.append(f"--browser-executable={chrome}")
    print(f"[gfx] {len(recs)} grafik, {f0} kare ciziliyor …", flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True,
                   timeout=float(os.environ.get("GFX_TIMEOUT", "1800")))
    pngs = sorted(f for f in os.listdir(raw) if f.lower().endswith(".png"))
    if len(pngs) < f0:
        raise RuntimeError(f"{f0} kare beklendi, {len(pngs)} geldi")
    for k, fn in enumerate(pngs[:f0]):
        os.replace(os.path.join(raw, fn), os.path.join(WORK, f"f_{k:05d}.png"))
    shutil.rmtree(raw, ignore_errors=True)
    return WORK


def prepare(script, tm, paras, fps=24):
    """assemble.py buradan girer. Grafik yoksa/kapaliysa None doner."""
    cfg = _cfg()
    if not cfg.get("on"):
        print("[gfx] kapali", flush=True)
        return None
    recs = plan(script, tm, paras, cfg, fps)
    if not recs:
        print("[gfx] bu videoda grafik cikmadi", flush=True)
        return None
    frames_dir = render(recs, cfg, fps)
    by_para = {}
    for r in recs:
        by_para.setdefault(r["idx"], []).append(r)
    # grafik giren paragrafta eski ortadaki yazi ayrica cizilmesin
    for i in by_para:
        try:
            paras[i][2]["card_title"] = ""
            paras[i][2]["card_lines"] = []
        except Exception:
            pass
    kinds = {}
    for r in recs:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    print(f"[gfx] hazir: {kinds}", flush=True)
    return Gfx(cfg, by_para, frames_dir, fps)


# ------------------------------------------------------------------ Remotion
TSX = {}
TSX["gfx-index.ts"] = r'''import { registerRoot } from "remotion";
import { GfxRoot } from "./GfxRoot";
registerRoot(GfxRoot);
'''
TSX["GfxRoot.tsx"] = r'''import React from "react";
import { Composition } from "remotion";
import { Gfx, GProps } from "./Gfx";

const sample: GProps = {
  total: 96,
  style: { family: "slab", font: "anton", side: "left", motion: "slide", skew: -12, radius: 0, margin: 90 },
  palette: { primary: [255, 60, 0], secondary: [49, 29, 0], ink: [16, 10, 4] },
  items: [{ kind: "punch", from: 0, dur: 96, lines: ["SAMPLE LINE"], size: 96 }],
};

export const GfxRoot: React.FC = () => (
  <Composition
    id="Gfx"
    component={Gfx}
    durationInFrames={96}
    fps={24}
    width={1920}
    height={480}
    defaultProps={sample}
    calculateMetadata={({ props }) => ({ durationInFrames: Math.max(1, Math.round(props.total || 1)) })}
  />
);
'''
TSX["Gfx.tsx"] = r'''import React, { useEffect, useState } from "react";
import {
  AbsoluteFill, Easing, continueRender, delayRender, interpolate, spring,
  staticFile, useCurrentFrame, useVideoConfig,
} from "remotion";

type RGB = [number, number, number];
export type GItem = {
  kind: string; from: number; dur: number; kicker?: string; lines: string[];
  size: number; sub?: string; subSize?: number; num?: number | null;
  decimals?: number; prefix?: string; suffix?: string; flip?: boolean;
};
export type GStyle = {
  family: string; font: string; side: string; motion: string;
  skew: number; radius: number; margin: number;
};
export type GProps = {
  items: GItem[]; style: GStyle; total: number;
  palette: { primary: RGB; secondary: RGB; ink: RGB };
};

const rgb = (c: RGB) => `rgb(${c[0]},${c[1]},${c[2]})`;
const rgba = (c: RGB, a: number) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const lum = (c: RGB) => 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2];
const CL = { extrapolateLeft: "clamp" as const, extrapolateRight: "clamp" as const };

const FONTS: Record<string, { fam: string; w: number; ls: number; lh: number }> = {
  anton: { fam: "GfxAnton", w: 400, ls: 0.01, lh: 1.1 },
  archivo: { fam: "GfxArchivo", w: 400, ls: 0, lh: 1.08 },
  oswald: { fam: "GfxOswald", w: 700, ls: 0.01, lh: 1.12 },
  inter: { fam: "GfxInter", w: 900, ls: -0.01, lh: 1.08 },
};

const useFonts = () => {
  const [h] = useState(() => delayRender("gfx-fonts"));
  useEffect(() => {
    const defs: [string, string, string][] = [
      ["GfxAnton", "Anton-Regular.ttf", "400"],
      ["GfxArchivo", "ArchivoBlack.ttf", "400"],
      ["GfxOswald", "Oswald-Var.ttf", "200 700"],
      ["GfxInter", "Inter-Var.ttf", "100 900"],
    ];
    Promise.all(defs.map(([fam, file, weight]) =>
      new FontFace(fam, `url(${staticFile(file)})`, { weight }).load()
        .then((f) => { (document as any).fonts.add(f); })
        .catch(() => undefined)))
      .then(() => continueRender(h));
  }, [h]);
};

const fmt = (v: number, dec: number) =>
  v.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });

const Plate: React.FC<{ it: GItem; st: GStyle; pal: GProps["palette"] }> = ({ it, st, pal }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const l = frame - it.from;
  if (l < 0 || l >= it.dur) return null;

  const P = pal.primary, I = pal.ink;
  const onP = lum(P) > 150 ? rgb(I) : "#fff";
  const F = FONTS[st.font] ?? FONTS.anton;
  const subFam = st.font === "oswald" ? "GfxInter" : "GfxOswald";
  const subW = st.font === "oswald" ? 700 : 600;
  let right = st.side === "right";
  if (it.flip) right = !right;
  const dir = right ? 1 : -1;

  const sp = spring({ frame: l, fps, config: { damping: 15, mass: 0.7, stiffness: 140 } });
  const ein = interpolate(l, [0, 15], [0, 1], { ...CL, easing: Easing.out(Easing.exp) });
  const out = interpolate(l, [it.dur - 9, it.dur - 1], [0, 1], { ...CL, easing: Easing.in(Easing.cubic) });
  const stag = (k: number) => interpolate(l, [3 + k * 3, 15 + k * 3], [0, 1], { ...CL, easing: Easing.out(Easing.cubic) });

  // ---- giris / cikis hareketi
  let wrap: React.CSSProperties = {};
  if (st.motion === "wipe") {
    const a = (1 - ein) * 100, b = out * 100;
    wrap = { clipPath: right ? `inset(-40px ${b}% -40px ${a}%)` : `inset(-40px ${a}% -40px ${b}%)` };
  } else if (st.motion === "rise") {
    wrap = { transform: `translateY(${(1 - ein) * 70 + out * 40}px)`, clipPath: `inset(${(1 - ein) * 100}% -60px -60px -60px)`, opacity: 1 - out };
  } else if (st.motion === "snap") {
    wrap = { transform: `scale(${0.8 + 0.2 * sp - 0.06 * out})`, transformOrigin: right ? "100% 100%" : "0% 100%", opacity: Math.min(1, l / 3) * (1 - out) };
  } else {
    wrap = { transform: `translateX(${dir * ((1 - sp) * 900 + out * 700)}px)`, opacity: Math.min(1, ein * 3) * (1 - out * out) };
  }

  // ---- sayi karti: yukari sayar
  let lines = it.lines;
  if (it.kind === "stat" && typeof it.num === "number") {
    const p = interpolate(l, [4, 26], [0, 1], { ...CL, easing: Easing.out(Easing.cubic) });
    lines = [`${it.prefix ?? ""}${fmt(it.num * p, p < 1 ? 0 : (it.decimals ?? 0))}${it.suffix ?? ""}`];
    if (p >= 1) lines = [`${it.prefix ?? ""}${fmt(it.num, it.decimals ?? 0)}${it.suffix ?? ""}`];
  }

  const main: React.CSSProperties = {
    fontFamily: F.fam, fontWeight: F.w, fontSize: it.size, lineHeight: F.lh,
    letterSpacing: `${F.ls}em`, whiteSpace: "nowrap", textTransform: "uppercase",
    fontVariantNumeric: "tabular-nums",
  };
  const small = (size: number): React.CSSProperties => ({
    fontFamily: subFam, fontWeight: subW, fontSize: size, lineHeight: 1.15,
    letterSpacing: "0.14em", whiteSpace: "nowrap", textTransform: "uppercase",
  });
  // sayi sayarken kutu genisligi oynamasin: son hali gorunmez olarak yer tutar
  const tx = (t: string): React.ReactNode => it.kind !== "stat" ? t : (
    <span style={{ position: "relative", display: "inline-block" }}>
      <span style={{ visibility: "hidden" }}>{it.lines[0]}</span>
      <span style={{ position: "absolute", top: 0, ...(right ? { right: 0 } : { left: 0 }) }}>{t}</span>
    </span>
  );
  const lineEl = (t: string, k: number, extra?: React.CSSProperties) => (
    <div key={k} style={{ ...main, ...extra, opacity: stag(k), transform: `translateY(${(1 - stag(k)) * 22}px)` }}>{tx(t)}</div>
  );
  const align = right ? "flex-end" : "flex-start";
  const ta = right ? "right" as const : "left" as const;
  const shadow = "0 16px 50px rgba(0,0,0,0.5)";
  const kick = it.kicker ? it.kicker : "";
  const sub = it.sub ? it.sub : "";
  const subSize = it.subSize ?? 34;
  const ks = stag(0), ss = stag(lines.length + 1);
  let body: React.ReactNode;

  if (st.family === "glass") {
    body = (
      <div style={{ background: rgba(I, 0.88), borderTop: `7px solid ${rgb(P)}`, borderRadius: st.radius, padding: "20px 40px 24px", boxShadow: shadow, textAlign: ta }}>
        {kick ? <div style={{ ...small(30), color: lum(P) < 70 ? "#fff" : rgb(P), opacity: ks, marginBottom: 4 }}>{kick}</div> : null}
        {lines.map((t, k) => lineEl(t, k, { color: "#fff" }))}
        {sub ? <div style={{ ...small(subSize), color: "rgba(255,255,255,0.8)", opacity: ss, marginTop: 8, paddingTop: 10, borderTop: "2px solid rgba(255,255,255,0.18)" }}>{sub}</div> : null}
      </div>
    );
  } else if (st.family === "paper") {
    const edge = right ? { borderRight: `20px solid ${rgb(P)}` } : { borderLeft: `20px solid ${rgb(P)}` };
    body = (
      <div style={{ background: "#f5f6f8", ...edge, borderRadius: st.radius, padding: "18px 44px 22px", boxShadow: shadow, textAlign: ta, transform: `rotate(${(1 - ein) * dir * 3}deg)` }}>
        {kick ? <div style={{ ...small(30), color: lum(P) > 170 ? rgb(I) : rgb(P), opacity: ks, marginBottom: 2 }}>{kick}</div> : null}
        {lines.map((t, k) => lineEl(t, k, { color: rgb(I) }))}
        {sub ? <div style={{ ...small(subSize), color: rgba(I, 0.72), opacity: ss, marginTop: 6 }}>{sub}</div> : null}
      </div>
    );
  } else if (st.family === "outline") {
    const ts = "0 5px 0 rgba(0,0,0,0.55), 0 10px 44px rgba(0,0,0,0.9), 0 0 18px rgba(0,0,0,0.55)";
    body = (
      <div style={{ display: "flex", flexDirection: "column", alignItems: align, padding: "0 6px 8px" }}>
        {kick ? <div style={{ ...small(30), background: rgb(P), color: onP, padding: "6px 18px 5px", opacity: ks, marginBottom: 8, borderRadius: st.radius }}>{kick}</div> : null}
        {lines.map((t, k) => lineEl(t, k, { color: "#fff", textShadow: ts }))}
        <div style={{ height: 10, width: "100%", background: rgb(P), marginTop: 10, transform: `scaleX(${stag(1)})`, transformOrigin: right ? "100% 50%" : "0% 50%", boxShadow: "0 6px 24px rgba(0,0,0,0.6)", borderRadius: st.radius }} />
        {sub ? <div style={{ ...small(subSize), color: "#fff", textShadow: "0 3px 16px rgba(0,0,0,0.95), 0 0 8px rgba(0,0,0,0.7)", opacity: ss, marginTop: 12 }}>{sub}</div> : null}
      </div>
    );
  } else if (st.family === "split") {
    body = (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "stretch", borderRadius: st.radius, overflow: "hidden", boxShadow: shadow, textAlign: ta }}>
        {kick ? <div style={{ ...small(30), background: rgb(P), color: onP, padding: "9px 34px 7px" }}><span style={{ opacity: ks }}>{kick}</span></div> : null}
        <div style={{ background: rgb(I), padding: "14px 34px 16px" }}>{lines.map((t, k) => lineEl(t, k, { color: "#fff" }))}</div>
        {sub ? <div style={{ ...small(subSize), background: rgb(P), color: onP, padding: "10px 34px 8px" }}><span style={{ opacity: ss }}>{sub}</span></div> : null}
      </div>
    );
  } else if (st.family === "tape") {
    body = (
      <div style={{ display: "flex", flexDirection: "column", alignItems: align, transform: `rotate(${-2 * (right ? -1 : 1)}deg)`, padding: "10px 4px 14px" }}>
        {kick ? <div style={{ ...small(30), background: rgb(I), color: "#fff", padding: "7px 20px 5px", opacity: ks }}>{kick}</div> : null}
        {lines.map((t, k) => (
          <div key={k} style={{ background: k % 2 === 0 ? rgb(P) : "#f5f6f8", padding: "2px 26px 6px", marginTop: k ? -4 : 0, marginLeft: right ? 0 : k * 26, marginRight: right ? k * 26 : 0, boxShadow: "0 10px 30px rgba(0,0,0,0.42)", opacity: Math.min(1, stag(k) * 2), transform: `translateX(${dir * (1 - stag(k)) * 60}px)` }}>
            <div style={{ ...main, color: k % 2 === 0 ? onP : rgb(I) }}>{tx(t)}</div>
          </div>
        ))}
        {sub ? <div style={{ ...small(subSize), background: rgb(I), color: "#fff", padding: "9px 22px 7px", marginTop: -2, opacity: ss, boxShadow: "0 10px 30px rgba(0,0,0,0.42)" }}>{sub}</div> : null}
      </div>
    );
  } else {
    // slab: egik kenarli ana renk blogu
    const sk = right ? -st.skew : st.skew;
    body = (
      <div style={{ display: "flex", flexDirection: "column", alignItems: align }}>
        {kick ? <div style={{ ...small(30), background: rgb(I), color: "#fff", padding: "8px 22px 6px", opacity: ks }}>{kick}</div> : null}
        <div style={{ position: "relative", padding: right ? "10px 36px 14px 62px" : "10px 62px 14px 36px" }}>
          <div style={{ position: "absolute", top: 0, bottom: 0, left: right ? 0 : -60, right: right ? -60 : 0, background: rgb(P), transform: `skewX(${sk}deg)`, transformOrigin: "50% 100%", boxShadow: shadow }} />
          <div style={{ position: "relative", textAlign: ta }}>{lines.map((t, k) => lineEl(t, k, { color: onP }))}</div>
        </div>
        {sub ? <div style={{ ...small(subSize), background: rgb(I), color: "#fff", padding: "10px 26px 8px", opacity: ss }}>{sub}</div> : null}
      </div>
    );
  }

  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: align, padding: `0 ${st.margin}px 34px` }}>
      <div style={wrap}>{body}</div>
    </AbsoluteFill>
  );
};

export const Gfx: React.FC<GProps> = ({ items, style, palette }) => {
  useFonts();
  const frame = useCurrentFrame();
  const live = items.filter((it) => frame >= it.from && frame < it.from + it.dur);
  return (
    <AbsoluteFill style={{ backgroundColor: "transparent" }}>
      {live.map((it) => <Plate key={it.from} it={it} st={style} pal={palette} />)}
    </AbsoluteFill>
  );
};
'''


if __name__ == "__main__":
    # kuru calisma: plan'i goster, cizme.  python3 scripts/gfx.py [script.json]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sp = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        BASE, "content", "current", "script.json")
    with open(sp) as f:
        _script = json.load(f)
    tp = os.path.join(BASE, "work", "timings.json")
    with open(tp) as f:
        _tm = json.load(f)
    _paras = [(si, sec, p) for si, sec in enumerate(_script["sections"])
              for p in sec["paragraphs"]]
    _c = _cfg()
    for r in plan(_script, _tm, _paras, _c, 24):
        _it = next(x for x in _tm["items"] if x["idx"] == r["idx"])
        print(f"{_it['start'] + r['at']:8.1f}s  {r['kind']:<7} "
              f"{' / '.join(r['lines'])}"
              + (f"   [{r.get('sub')}]" if r.get("sub") else ""))
