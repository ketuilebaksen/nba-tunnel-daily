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


def name_from_filename(path):
    """"OG_Anunoby_2.jpg" -> ["og", "anunoby"]"""
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = _ascii(stem).lower()
    stem = re.sub(r"[^a-z']+", " ", stem)
    words = [w.strip("'") for w in stem.split()]
    out = []
    for w in words:
        if not w or w.isdigit() or w in _JUNK:
            continue
        out.append(w)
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
    toks = [(t, _clean(w)) for t, w in words]
    toks = [(t, w) for t, w in toks if w]
    if not toks:
        return None

    best = None                                   # (position, paths, name, t)
    for i, (t, w) in enumerate(toks):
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

    for i, (t, w) in enumerate(toks):
        if w in index["surname"]:
            return index["surname"][w], w, t
    return None
