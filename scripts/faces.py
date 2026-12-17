#!/usr/bin/env python3
"""
faces.py — "who is being talked about right now, and do we have their photo?"

The owner uploads player photos named after the player: "Jalen Brunson.jpg",
karl-anthony-towns.png, OG_Anunoby_2.jpg, brunson.webp. This turns that pile
into an index and answers, for any slice of the narration, which photo belongs
on screen.

Two things make this harder than a substring search:

  - A narrator says "Brunson" ten times for every "Jalen Brunson", so the
    surname has to be a key. But two players can share a surname, and then
    the surname on its own means nothing — those keys are dropped and only
    the full name matches.
  - "in" is inside "Minnesota". Matching has to be on whole words, which is
    why the spoken text arrives here as a list of words, not as a string.
"""
import os
import re
import unicodedata

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".JPG", ".JPEG", ".PNG")

# Filename noise that is not part of anybody's name.
_JUNK = {
    "photo", "photos", "foto", "image", "img", "pic", "picture", "headshot",
    "portrait", "action", "copy", "final", "edit", "new", "old", "hd", "4k",
    "1080", "1080p", "720", "720p", "2024", "2025", "2026", "nba", "nfl",
    "ncaa", "getty", "ap", "usatsi", "press", "wallpaper", "poster",
}
# Short words that are never a usable surname key on their own.
_STOP = {
    "jr", "sr", "ii", "iii", "iv", "the", "and", "for", "von", "van", "de",
    "la", "le", "da", "di", "el",
}


def _ascii(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c))


_TEAM = None
# Kisi olmayan kareler ("browns_celebration_01"). Genel havuzda kalirlar,
# yalnizca "bu kisi anilinca goster" eslemesine girmezler.
_GENERIC = {
    "celebration", "defense", "offense", "logo", "stadium", "fans", "crowd",
    "team", "huddle", "sideline", "field", "arena", "court", "helmet",
    "jersey", "practice", "training", "camp", "locker", "tunnel", "flag",
}


def _team_words():
    """Kanalin takim adlari (channel.json): dosya adinin basindaki takim
    oneki ("browns_carson-schwesinger_01_1100x734.jpg") kisi adi sanilmasin."""
    global _TEAM
    if _TEAM is None:
        _TEAM = set()
        try:
            import json
            here = os.path.dirname(os.path.abspath(__file__))
            with open(os.path.join(here, "..", "channel.json")) as f:
                cfg = json.load(f)
            for k in ("team", "nickname", "name", "short", "city"):
                v = cfg.get(k)
                if isinstance(v, str):
                    _TEAM.update(_ascii(v).lower().split())
        except Exception:
            pass
    return _TEAM


def name_from_filename(path):
    """"OG_Anunoby_2.jpg" -> ["og", "anunoby"]
    "browns_carson-schwesinger_01_1100x734.jpg" -> ["carson", "schwesinger"]"""
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = _ascii(stem).lower()
    # Rakam iceren parcalar (01, 1100x734, 49ers, karma kodlar) isim degil.
    # Eskiden "1100x734" harf filtresinden "x" olarak cikip ismin sonuna
    # ekleniyor, hicbir fotograf seslendirmeyle eslesmiyordu.
    toks = [t for t in re.split(r"[\s_.\-]+", stem)
            if t and not any(c.isdigit() for c in t)]
    if any(t in _GENERIC for t in toks):
        return []                       # kalabalik/stadyum: kisi degil
    team = _team_words()
    while len(toks) > 1 and re.sub(r"[^a-z]", "", toks[0]) in team:
        toks.pop(0)
    stem = re.sub(r"[^a-z']+", " ", " ".join(toks))
    words = [w.strip("'") for w in stem.split()]
    out = []
    for w in words:
        if not w or w.isdigit() or w in _JUNK:
            continue
        out.append(w)
    # "James_Cook_III.jpg" ile "James_Cook.jpg" ayni insan: sonek kalkmazsa
    # "cook" iki ayri kisiye isaret ediyor sanilip belirsiz diye atiliyordu.
    while len(out) > 2 and out[-1] in ("jr", "sr", "ii", "iii", "iv", "v"):
        out.pop()
    return out


def build_index(paths):
    """{'full name': [paths]}, {'surname': [paths]} — surname keys that point
    at more than one person are dropped, because they are ambiguous."""
    full, by_surname, owner_of_surname = {}, {}, {}
    for p in paths:
        if not p.lower().endswith(tuple(e.lower() for e in IMAGE_EXT)):
            continue
        words = name_from_filename(p)
        if not words:
            continue
        key = " ".join(words)
        full.setdefault(key, []).append(p)
        surname = words[-1]
        if len(words) > 1 and surname in _STOP and len(words) > 2:
            surname = words[-2]
        if len(surname) < 4 or surname in _STOP:
            continue
        owner_of_surname.setdefault(surname, set()).add(key)
        by_surname.setdefault(surname, []).append(p)
    for s, owners in owner_of_surname.items():
        if len(owners) > 1:                       # two players, same surname
            by_surname.pop(s, None)
    return {"full": full, "surname": by_surname}


def people(index):
    return sorted(index["full"])


def _clean(w):
    return re.sub(r"[^a-z']", "", _ascii(str(w)).lower()).strip("'")


def find(index, words):
    """Who is named in this stretch of speech?

    `words` is [(start_seconds, word), ...] for one cut. Returns
    (paths, name, spoken_at) for the first person named, or None.
    A full name beats a surname, and an earlier mention beats a later one,
    so the picture lands while the name is still in the air.
    """
    if not words:
        return None
    # Buyuk harf bilgisi tutuluyor: "Bridges" oyuncu, "bridges" koprudur.
    # Gercek bir metinde tam olarak bu oldu — 38. saniyede "bridges" kelimesi
    # gecti ve Mikal Bridges'in fotografi geldi. Whisper ozel isimleri buyuk
    # harfle yaziyor, o yuzden sadece soyadiyla eslesen bir aday icin kelimenin
    # buyuk harfle baslamasi sart.
    toks = []
    for t, w in words:
        c = _clean(w)
        if c:
            toks.append((t, c, str(w)[:1].isupper()))
    if not toks:
        return None

    best = None                                   # (position, paths, name, t)
    for i, (t, w, _cap) in enumerate(toks):
        for span in (3, 2):                       # "karl anthony towns" first
            if i + span > len(toks):
                continue
            key = " ".join(x[1] for x in toks[i:i + span])
            if key in index["full"]:
                cand = (i, index["full"][key], key, t)
                if best is None or cand[0] < best[0]:
                    best = cand
                break
    if best:
        return best[1], best[2], best[3]

    for i, (t, w, cap) in enumerate(toks):
        if w in index["surname"] and (cap or i == 0):
            return index["surname"][w], w, t
    return None


# ------------------------------------------------- oyuncu veritabani
# scripts/players.json: resmi takim kadro sayfalarindan derlenmis
# isim -> takim/lig eslemesi. Iki ise yariyor:
#   1. Metinden cikan bir ismin gercekten oyuncu olup olmadigini soyluyor
#      (muhabirler, sunucular, rastgele buyuk harfli ikililer elenir).
#   2. Fotograf ararken takim adini sorguya katiyor — "Jalen Brunson
#      New York Knicks basketball" aramasi "Jalen Brunson basketball"
#      aramasindan cok daha isabetli.
_PLAYERS = None
_PSUR = None
_SUFFIX = ("jr", "sr", "ii", "iii", "iv", "v")


def _pkey(name):
    return " ".join(w for w in re.split(r"[^A-Za-z']+", _ascii(str(name)).lower()) if w)


def load_players(script_dir=None):
    """scripts/players.json -> {isim: {name, team, league, src, alts}}"""
    global _PLAYERS, _PSUR
    if _PLAYERS is not None:
        return _PLAYERS
    raw = {}
    d = script_dir or os.path.dirname(os.path.abspath(__file__))
    try:
        import json
        with open(os.path.join(d, "players.json"), encoding="utf-8") as f:
            raw = (json.load(f) or {}).get("players") or {}
    except Exception:
        raw = {}
    _PLAYERS = {}
    _PSUR = {}
    for k, v in raw.items():
        key = _pkey(v.get("name") or k)
        if not key:
            continue
        w = key.split()
        keys = [key]
        # "James Cook III" metinde "James Cook" diye geciyor
        while len(w) > 2 and w[-1] in _SUFFIX:
            w = w[:-1]
            keys.append(" ".join(w))
        for kk in keys:
            _PLAYERS.setdefault(kk, v)
        sur = w[-1]
        if len(sur) >= 4:
            _PSUR.setdefault(sur, []).append(v)
    return _PLAYERS


def player_info(name, script_dir=None, prefer_team=""):
    """Bu isim bilinen bir oyuncu mu? Oyleyse takimi ve ligi.

    prefer_team: ayni ad birden fazla takimda geciyorsa (NFL'de iki Josh
    Allen var) kanalin kendi takimi tercih edilir.
    """
    db = load_players(script_dir)
    if not db:
        return None
    key = _pkey(name)
    if not key:
        return None
    hit = db.get(key)
    words = key.split()
    if hit is None and len(words) > 2:
        for i in range(len(words) - 1):
            hit = db.get(words[i] + " " + words[-1])
            if hit:
                break
    if hit is None and len(words) == 1:
        m = _PSUR.get(words[0]) or []
        if len({v["name"] for v in m}) == 1:
            hit = m[0]
    if hit is None:
        return None
    pt = _pkey(prefer_team)
    if pt and _pkey(hit.get("team")) != pt:
        for a in (hit.get("alts") or []):
            if _pkey(a.get("team")) == pt:
                out = dict(hit)
                out.update({"team": a.get("team"), "league": a.get("league"),
                            "src": a.get("src")})
                return out
    return hit
