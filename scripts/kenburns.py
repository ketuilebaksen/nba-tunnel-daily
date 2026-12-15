"""kenburns.py - her goruntuye sakin bir yakinlasma / uzaklasma ve kaydirma.

Her kesimde hareket degisiyor: merkeze yakinlasma, merkezden uzaklasma,
soldan saga, sagdan sola, yukaridan asagi, asagidan yukari ve dort capraz.
Ayni hareket ve ayni aile (merkez / yatay / dikey / capraz) art arda gelmiyor.

Neden perspective filtresi: ffmpeg'in zoompan'i pencereyi tam piksele
yuvarliyor ve yavas harekette goruntu titriyor. Olctuk: zoompan (4K'ya
buyutup bile) kareden kareye hiz dalgalanmasi ortalama 0.36 px, perspective
0.06 px. Profesyonel sakinlik icin fark bu.
"""
import math
import random

# ad (goruntunun EKRANDA gittigi yon), aile, pencere baslangic (fx, fy),
# pencere bitis (fx, fy), zoom yonu. fx/fy: pencerenin bos alandaki yeri
# (0 = sol/ust, 1 = sag/alt). Pencere saga kayinca goruntu sola akar.
PATTERNS = [
    ("merkeze yakinlasma", "merkez", (0.5, 0.5), (0.5, 0.5), "in"),
    ("merkezden uzaklasma", "merkez", (0.5, 0.5), (0.5, 0.5), "out"),
    ("sagdan sola", "yatay", (0.0, 0.5), (1.0, 0.5), None),
    ("soldan saga", "yatay", (1.0, 0.5), (0.0, 0.5), None),
    ("asagidan yukari", "dikey", (0.5, 0.0), (0.5, 1.0), None),
    ("yukaridan asagi", "dikey", (0.5, 1.0), (0.5, 0.0), None),
    ("sag alttan sol uste", "capraz", (0.0, 0.0), (1.0, 1.0), None),
    ("sol ustten sag alta", "capraz", (1.0, 1.0), (0.0, 0.0), None),
    ("sol alttan sag uste", "capraz", (1.0, 0.0), (0.0, 1.0), None),
    ("sag ustten sol alta", "capraz", (0.0, 1.0), (1.0, 0.0), None),
]

W, H = 1920, 1080
PAN_SPEED = 24.0      # ortalama ekran pikseli / saniye: sakin
ZOOM_SPEED = 0.018    # saniyede yakinlasma orani
ZOOM_MAX = 0.10       # merkez hareketinde en fazla %10
PAN_ZOOM = (1.08, 1.12)   # kaydirmada hafif yakinlasma ya da uzaklasma da var

_rng = random.Random()
_last = {"name": None, "family": None, "pan_in": False}
_used = {}


def _pick():
    pool = [p for p in PATTERNS
            if p[0] != _last["name"] and p[1] != _last["family"]]
    p = _rng.choice(pool)
    _last["name"], _last["family"] = p[0], p[1]
    _used[p[0]] = _used.get(p[0], 0) + 1
    return p


def _num(v):
    return f"{v:.5f}"


def move(dur, fps, base=1.0):
    """Bir kesim icin perspective filtresi. Girdi tam 1920x1080 olmali.

    base: kesimin kendi yakinlastirmasi (cut-in) varsa onun ustune eklenir.
    """
    n = max(2, int(round(dur * fps)))
    name, family, (fx0, fy0), (fx1, fy1), zdir = _pick()
    if family == "merkez":
        dz = min(ZOOM_MAX, ZOOM_SPEED * dur)
        z0, z1 = (1.0, 1.0 + dz) if zdir == "in" else (1.0 + dz, 1.0)
    else:
        _last["pan_in"] = not _last["pan_in"]
        z0, z1 = PAN_ZOOM if _last["pan_in"] else PAN_ZOOM[::-1]
        # yol uzunlugunu sure ile sinirla: kisa kesimde kisa yol, hep ayni hiz
        zmin = min(z0, z1)
        full = math.hypot((fx1 - fx0) * W, (fy1 - fy0) * H) * (zmin - 1)
        s = min(1.0, PAN_SPEED * dur / full) if full > 0 else 0.0
        fx0, fx1 = 0.5 + (fx0 - 0.5) * s, 0.5 + (fx1 - 0.5) * s
        fy0, fy1 = 0.5 + (fy0 - 0.5) * s, 0.5 + (fy1 - 0.5) * s
    z0, z1 = z0 * base, z1 * base

    # yumusak basla, yumusak bitir (kosinus)
    e = f"((1-cos(PI*clip(on/{n - 1},0,1)))/2)"
    z = f"({_num(z0)}+{_num(z1 - z0)}*{e})"
    fx = f"({_num(fx0)}+{_num(fx1 - fx0)}*{e})"
    fy = f"({_num(fy0)}+{_num(fy1 - fy0)}*{e})"
    ww, hh = f"(W/{z})", f"(H/{z})"
    x, y = f"((W-{ww})*{fx})", f"((H-{hh})*{fy})"
    return (f"perspective=x0='{x}':y0='{y}':x1='{x}+{ww}':y1='{y}':"
            f"x2='{x}':y2='{y}+{hh}':x3='{x}+{ww}':y3='{y}+{hh}':"
            f"interpolation=linear:eval=frame")


def report():
    if _used:
        top = ", ".join(f"{k} x{v}" for k, v in sorted(_used.items(), key=lambda kv: -kv[1]))
        print(f"[assemble] kamera hareketleri ({sum(_used.values())} kesim): {top}", flush=True)
