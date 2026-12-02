"""Reklam tarzı Reels kurgusu.

İşlenmiş fotoğraflardan (ve varsa video parçalarından) her seferinde farklı görünen,
geçişli, yazılı ve kapanış kartlı dikey video üretir.

- 6 kurgu stili var (zarif, dinamik, sinematik, moda, vitrin, ritim). Her stilin kendi
  geçişleri, kamera hareketleri, renk tonu, yazı düzeni ve sahne süresi vardır.
- Stil, aynı işletmenin son videolarında kullanılanlardan farklı seçilir.
- Sahne sırası, geçişler, hareketler ve yazı düzeni tohum (seed) ile rastgele seçilir;
  "Farklı kurgu" istenince yeni tohumla bambaşka bir video çıkar.
- Fotoğraf hareketleri Pillow ile alt piksel hassasiyetinde çizilir (titreme olmaz).
- Depodaki muzik/ klasörüne telifsiz müzik (mp3/m4a/wav) konursa rastgele biri eklenir.
"""
import colorsys
import glob
import math
import os
import random
import subprocess

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import gorsel

G, Y = 1080, 1920          # çıktı
KG, KY = 2160, 3840        # çalışma tuvali (2x: yakınlaşmada netlik)
FPS = 30
MUZIK_KLASORU = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "muzik")

# ------------------------------------------------------------------ stiller
STILLER = {
    "zarif": {
        "gecisler": ["fade", "dissolve", "fadeblack", "smoothup", "fadegrays"],
        "gecis_sn": 0.8, "sahne_sn": 3.0,
        "hareketler": ["zoom_in", "zoom_out", "pan_sag", "pan_sol", "pan_yukari"],
        "yumusama": "icdis", "ton": "sicak", "vinyet": True, "bant": False,
        "baslik": ["orta_ince", "alt_bant"], "kapanis": ["cizgili", "sade"],
    },
    "dinamik": {
        "gecisler": ["slideleft", "slideright", "smoothleft", "smoothright", "slideup", "zoomin"],
        "gecis_sn": 0.35, "sahne_sn": 1.9,
        "hareketler": ["punch", "zoom_in", "pan_sag", "pan_sol", "capraz"],
        "yumusama": "cikis", "ton": "canli", "vinyet": False, "bant": False,
        "baslik": ["kalin_buyuk", "sol_ust"], "kapanis": ["blok", "cizgili"],
    },
    "sinematik": {
        "gecisler": ["wipeleft", "wiperight", "circleopen", "fadeblack", "hblur", "smoothdown"],
        "gecis_sn": 0.7, "sahne_sn": 3.2,
        "hareketler": ["pan_sag", "pan_sol", "pan_yukari", "pan_asagi", "zoom_in"],
        "yumusama": "icdis", "ton": "sinema", "vinyet": True, "bant": True,
        "baslik": ["orta_ince", "alt_bant"], "kapanis": ["sade", "cizgili"],
    },
    "moda": {
        "gecisler": ["zoomin", "circlecrop", "radial", "diagtl", "diagbr", "squeezev", "rectcrop"],
        "gecis_sn": 0.55, "sahne_sn": 2.5,
        "hareketler": ["zoom_in", "zoom_out", "capraz", "detay", "pan_yukari"],
        "yumusama": "icdis", "ton": "parlak", "vinyet": False, "bant": False,
        "baslik": ["kalin_buyuk", "sol_ust", "kutu"], "kapanis": ["blok", "cizgili"],
    },
    "vitrin": {
        "gecisler": ["slideup", "slidedown", "smoothup", "fadewhite", "wipeup"],
        "gecis_sn": 0.5, "sahne_sn": 2.7,
        "hareketler": ["kart"],
        "yumusama": "cikis", "ton": "dogal", "vinyet": False, "bant": False,
        "baslik": ["sol_ust", "kutu"], "kapanis": ["blok", "sade"],
    },
    "ritim": {
        "gecisler": ["fadewhite", "hlslice", "vuslice", "pixelize", "rectcrop", "slideleft"],
        "gecis_sn": 0.3, "sahne_sn": 1.6,
        "hareketler": ["punch", "detay", "zoom_out", "capraz"],
        "yumusama": "cikis", "ton": "canli", "vinyet": False, "bant": False,
        "baslik": ["kalin_buyuk", "kutu"], "kapanis": ["blok", "cizgili"],
    },
}

TONLAR = {
    "sicak": "colorbalance=rs=0.04:gs=0.01:bs=-0.04:rm=0.03:bm=-0.02,eq=saturation=1.06:contrast=1.03",
    "canli": "eq=saturation=1.14:contrast=1.06:brightness=0.01",
    "sinema": "colorbalance=rs=-0.04:bs=0.05:rh=0.05:bh=-0.04,eq=contrast=1.08:saturation=0.92",
    "parlak": "eq=brightness=0.03:saturation=1.08:contrast=1.02",
    "dogal": "eq=saturation=1.03",
}

KAPANIS_CAGRILARI = [
    "Bilgi için DM",
    "Detaylar için DM'den yazın",
    "Sipariş ve bilgi için DM",
    "Keşfetmek için profili ziyaret edin",
]


# ------------------------------------------------------------------ yardımcılar
def _ffmpeg(*args):
    komut = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    r = subprocess.run(komut, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg hatası: {r.stderr[-800:]}")


def _yumusat(p, tur):
    p = max(0.0, min(1.0, p))
    if tur == "cikis":            # hızlı başlayıp yavaşlar
        return 1 - (1 - p) ** 3
    if tur == "giris":
        return p ** 3
    return p * p * (3 - 2 * p)    # içten dışa (smoothstep)


_MONTSERRAT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fontlar", "Montserrat.ttf")
_AGIRLIKLAR = {"kalin": 800, "orta": 600, "ince": 300}
_YEDEK = {"kalin": "DejaVuSans-Bold.ttf", "orta": "DejaVuSans-Bold.ttf", "ince": "DejaVuSans.ttf"}


def _font(agirlik, boyut):
    """Depodaki Montserrat (değişken yazı tipi, OFL lisanslı); yoksa DejaVu."""
    from PIL import ImageFont
    if os.path.exists(_MONTSERRAT):
        try:
            f = ImageFont.truetype(_MONTSERRAT, boyut)
            f.set_variation_by_axes([_AGIRLIKLAR[agirlik]])
            return f
        except Exception:  # noqa: BLE001
            pass
    try:
        return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/{_YEDEK[agirlik]}", boyut)
    except OSError:
        return gorsel.font(boyut)


def _buyuk(metin):
    """Türkçe büyük harf (i→İ, ı→I)."""
    return metin.replace("i", "İ").replace("ı", "I").upper()


def _vurgu_rengi(img):
    """Fotoğrafın baskın renginden doygun bir vurgu rengi çıkarır."""
    k = img.resize((40, 40)).convert("RGB")
    renkler = sorted(k.getcolors(1600), reverse=True)
    for _, (r, g, b) in renkler:
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > 0.25 and 0.25 < v < 0.95:
            r2, g2, b2 = colorsys.hsv_to_rgb(h, min(1, s * 1.2 + 0.15), min(1, max(v, 0.75)))
            return int(r2 * 255), int(g2 * 255), int(b2 * 255)
    return (212, 175, 105)  # altın


# ------------------------------------------------------------------ tuval
def _sigdir(img, en, boy):
    """Oranı koruyarak (gerekirse büyüterek) en x boy kutusuna sığdırır."""
    o = min(en / img.width, boy / img.height)
    return img.resize((max(1, round(img.width * o)), max(1, round(img.height * o))), Image.LANCZOS)


def _tuval(img):
    """Fotoğrafı 2x dikey tuvale yerleştirir.
    Dikey fotoğraflar (3:4'e kadar) ekranı doldurur; kare/yatay olanlar bulanık fon üstünde
    tam genişlikte durur (ürün kesilmez)."""
    oran = img.width / img.height
    if oran <= (KG / KY) * 1.45:
        return ImageOps.fit(img, (KG, KY), Image.LANCZOS, centering=(0.5, 0.4))
    fon = ImageOps.fit(img, (KG, KY), Image.BILINEAR).filter(ImageFilter.GaussianBlur(60))
    fon = Image.blend(fon, Image.new("RGB", (KG, KY), (235, 235, 235)), 0.2)
    on = _sigdir(img, int(KG * 0.96), int(KY * 0.8))
    fon.paste(on, ((KG - on.width) // 2, int((KY - on.height) * 0.45)))
    return fon


def _kart_hazirla(img, rng):
    """Vitrin stili: bulanık koyu fon + beyaz çerçeveli, gölgeli fotoğraf kartı."""
    fon = ImageOps.fit(img, (KG, KY), Image.LANCZOS).filter(ImageFilter.GaussianBlur(60))
    fon = Image.blend(fon, Image.new("RGB", (KG, KY), (20, 20, 20)), 0.35)
    kart_g = int(KG * rng.uniform(0.74, 0.82))
    on = _sigdir(img, kart_g, int(KY * 0.70))
    kenar = int(KG * 0.018)
    kart = Image.new("RGB", (on.width + 2 * kenar, on.height + 2 * kenar), (250, 250, 248))
    kart.paste(on, (kenar, kenar))
    golge = Image.new("RGBA", (kart.width + 160, kart.height + 160), (0, 0, 0, 0))
    ImageDraw.Draw(golge).rectangle([80, 100, 80 + kart.width, 100 + kart.height], fill=(0, 0, 0, 150))
    golge = golge.filter(ImageFilter.GaussianBlur(40))
    return fon, kart, golge


# ------------------------------------------------------------------ hareketler
def _hareket(ad, e):
    """(zoom, x_oran, y_oran) — x/y oranı görüş penceresinin kaydırılabilir alandaki yeri."""
    if ad == "zoom_in":
        return 1.0 + 0.16 * e, 0.5, 0.45
    if ad == "zoom_out":
        return 1.16 - 0.16 * e, 0.5, 0.45
    if ad == "pan_sag":
        return 1.14, e, 0.45
    if ad == "pan_sol":
        return 1.14, 1 - e, 0.45
    if ad == "pan_yukari":
        return 1.14, 0.5, 1 - e
    if ad == "pan_asagi":
        return 1.14, 0.5, e
    if ad == "capraz":
        return 1.06 + 0.12 * e, 0.3 + 0.4 * e, 0.6 - 0.2 * e
    if ad == "punch":
        hizli = 1 - math.exp(-7 * e)
        return 1.0 + 0.12 * hizli + 0.03 * e, 0.5, 0.42
    if ad == "detay":
        return 1.48 - 0.10 * e, 0.5, 0.28
    if ad == "detay_alt":
        return 1.42 - 0.10 * e, 0.5, 0.72
    return 1.0 + 0.1 * e, 0.5, 0.5


def _foto_sahnesi(img, ad, sure, yumusama, cikis, rng):
    """Fotoğraf sahnesini kare kare çizip mp4 yazar."""
    kare_sayisi = max(2, round(sure * FPS))
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{G}x{Y}", "-r", str(FPS), "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", cikis],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        if ad == "kart":
            fon, kart, golge = _kart_hazirla(img, rng)
            yon = rng.choice([1, -1])
            for i in range(kare_sayisi):
                p = i / (kare_sayisi - 1)
                z = 1.0 + 0.08 * p
                w, h = KG / z, KY / z
                l, t = (KG - w) / 2, (KY - h) / 2
                kare = fon.resize((G, Y), Image.BILINEAR, box=(l, t, l + w, t + h))
                giris = _yumusat(min(1.0, p / 0.28), "cikis")
                olcek = (0.90 + 0.10 * giris) * (1 + 0.03 * p) / 2
                kw, kh = int(kart.width * olcek), int(kart.height * olcek)
                k = kart.resize((kw, kh), Image.BICUBIC)
                gw, gh = int(golge.width * olcek), int(golge.height * olcek)
                gl = golge.resize((gw, gh), Image.BILINEAR)
                kx = (G - kw) // 2 + int(yon * 40 * (1 - giris))
                ky = (Y - kh) // 2 - 30 + int(140 * (1 - giris))
                kare.paste(gl, (kx - int(80 * olcek), ky - int(80 * olcek)), gl)
                kare.paste(k, (kx, ky))
                ff.stdin.write(kare.tobytes())
        else:
            tuval = _tuval(img)
            for i in range(kare_sayisi):
                e = _yumusat(i / (kare_sayisi - 1), yumusama)
                z, xo, yo = _hareket(ad, e)
                z = max(z, 1.0)
                w, h = KG / z, KY / z
                l = min(max((KG - w) * xo, 0.0), KG - w)
                t = min(max((KY - h) * yo, 0.0), KY - h)
                kare = tuval.resize((G, Y), Image.BICUBIC, box=(l, t, l + w, t + h))
                ff.stdin.write(kare.tobytes())
        ff.stdin.close()
        ff.wait()
    finally:
        if ff.poll() is None:
            ff.kill()
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg sahne hatası: {ff.stderr.read().decode()[-500:]}")


def _video_sahnesi(giris, sure, cikis):
    _ffmpeg(
        "-i", giris, "-t", f"{sure:.3f}",
        "-vf", f"scale={G}:{Y}:force_original_aspect_ratio=increase,crop={G}:{Y},fps={FPS},format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", cikis,
    )


# ------------------------------------------------------------------ yazılar
def _sar(c, metin, f, en):
    return gorsel._sar(metin, f, en, c)  # noqa: SLF001


def _baslik_png(metin, duzen, vurgu, yol):
    k = Image.new("RGBA", (G, Y), (0, 0, 0, 0))
    if not metin:
        k.save(yol)
        return
    c = ImageDraw.Draw(k)
    if duzen == "kalin_buyuk":
        f = _font("kalin", 92)
        satirlar = _sar(c, _buyuk(metin), f, int(G * 0.84))
        while len(satirlar) > 3:
            f = _font("kalin", f.size - 8)
            satirlar = _sar(c, _buyuk(metin), f, int(G * 0.84))
        sy = int(f.size * 1.12)
        ust = int(Y * 0.40) - sy * len(satirlar) // 2
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            x, yy = (G - w) / 2, ust + i * sy
            c.text((x + 4, yy + 5), s, font=f, fill=(0, 0, 0, 140))
            c.text((x, yy), s, font=f, fill=(255, 255, 255, 255))
        cy = ust + sy * len(satirlar) + 26
        c.rectangle([G / 2 - 70, cy, G / 2 + 70, cy + 10], fill=vurgu + (255,))
    elif duzen == "orta_ince":
        f = _font("ince", 70)
        satirlar = _sar(c, metin, f, int(G * 0.78))
        sy = int(f.size * 1.3)
        blok = sy * len(satirlar)
        ust = int(Y * 0.46) - blok // 2
        c.rectangle([0, ust - 70, G, ust + blok + 50], fill=(0, 0, 0, 95))
        c.line([G / 2 - 60, ust - 34, G / 2 + 60, ust - 34], fill=vurgu + (255,), width=4)
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + i * sy), s, font=f, fill=(255, 255, 255, 255))
    elif duzen == "sol_ust":
        f = _font("kalin", 80)
        satirlar = _sar(c, metin, f, int(G * 0.72))
        sy = int(f.size * 1.15)
        x, ust = 90, int(Y * 0.105)
        c.rectangle([x - 34, ust + 6, x - 20, ust + sy * len(satirlar) - 10], fill=vurgu + (255,))
        for i, s in enumerate(satirlar):
            c.text((x + 4, ust + i * sy + 5), s, font=f, fill=(0, 0, 0, 130))
            c.text((x, ust + i * sy), s, font=f, fill=(255, 255, 255, 255))
    elif duzen == "kutu":
        f = _font("kalin", 66)
        satirlar = _sar(c, metin, f, int(G * 0.74))
        sy = int(f.size * 1.22)
        en = max(c.textlength(s, font=f) for s in satirlar)
        pad = 44
        ust = int(Y * 0.60)
        c.rounded_rectangle([(G - en) / 2 - pad, ust - pad, (G + en) / 2 + pad, ust + sy * len(satirlar) + pad * 0.6],
                            radius=26, fill=(255, 255, 255, 232))
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + i * sy), s, font=f, fill=(25, 25, 25, 255))
    else:  # alt_bant
        f = _font("orta", 62)
        satirlar = _sar(c, metin, f, int(G * 0.82))
        sy = int(f.size * 1.25)
        blok = sy * len(satirlar)
        ust = int(Y * 0.70)
        for i in range(260):
            a = int(170 * (i / 260) ** 1.4)
            c.line([(0, ust - 120 + i), (G, ust - 120 + i)], fill=(0, 0, 0, a))
        c.rectangle([0, ust + 140, G, ust + blok + 200], fill=(0, 0, 0, 170))
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + 40 + i * sy), s, font=f, fill=(255, 255, 255, 255))
    k.save(yol)


def _kapanis_png(firma_ad, cagri, duzen, vurgu, yol):
    k = Image.new("RGBA", (G, Y), (0, 0, 0, 0))
    c = ImageDraw.Draw(k)
    if duzen == "blok":
        c.rectangle([0, 0, G, Y], fill=(0, 0, 0, 120))
        f = _font("kalin", 96)
        satirlar = _sar(c, _buyuk(firma_ad), f, int(G * 0.84))
        while len(satirlar) > 2 and f.size > 50:
            f = _font("kalin", f.size - 8)
            satirlar = _sar(c, _buyuk(firma_ad), f, int(G * 0.84))
        sy = int(f.size * 1.1)
        ust = int(Y * 0.42) - sy * len(satirlar) // 2
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + i * sy), s, font=f, fill=(255, 255, 255, 255))
        fy = ust + sy * len(satirlar) + 40
        f2 = _font("orta", 46)
        w2 = c.textlength(cagri, font=f2)
        c.rounded_rectangle([(G - w2) / 2 - 40, fy, (G + w2) / 2 + 40, fy + 96], radius=48, fill=vurgu + (255,))
        c.text(((G - w2) / 2, fy + 22), cagri, font=f2, fill=(255, 255, 255, 255))
    elif duzen == "cizgili":
        c.rectangle([0, 0, G, Y], fill=(10, 10, 10, 150))
        f = _font("ince", 84)
        satirlar = _sar(c, firma_ad, f, int(G * 0.8))
        sy = int(f.size * 1.2)
        ust = int(Y * 0.44) - sy * len(satirlar) // 2
        c.line([G / 2 - 140, ust - 50, G / 2 + 140, ust - 50], fill=vurgu + (255,), width=3)
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + i * sy), s, font=f, fill=(255, 255, 255, 255))
        alt = ust + sy * len(satirlar) + 30
        c.line([G / 2 - 140, alt, G / 2 + 140, alt], fill=vurgu + (255,), width=3)
        f2 = _font("orta", 42)
        w2 = c.textlength(cagri, font=f2)
        c.text(((G - w2) / 2, alt + 46), cagri, font=f2, fill=(235, 235, 235, 255))
    else:  # sade
        for i in range(Y):
            a = int(210 * max(0, (i - Y * 0.35) / (Y * 0.65)) ** 1.2)
            c.line([(0, i), (G, i)], fill=(0, 0, 0, a))
        f = _font("kalin", 78)
        satirlar = _sar(c, firma_ad, f, int(G * 0.84))
        sy = int(f.size * 1.15)
        ust = int(Y * 0.70)
        for i, s in enumerate(satirlar):
            w = c.textlength(s, font=f)
            c.text(((G - w) / 2, ust + i * sy), s, font=f, fill=(255, 255, 255, 255))
        f2 = _font("orta", 42)
        w2 = c.textlength(cagri, font=f2)
        c.text(((G - w2) / 2, ust + sy * len(satirlar) + 30), cagri, font=f2, fill=vurgu + (255,))
    k.save(yol)


def _isaret_png(firma_ad, yol):
    k = Image.new("RGBA", (G, Y), (0, 0, 0, 0))
    c = ImageDraw.Draw(k)
    f = _font("orta", 34)
    metin = _buyuk(firma_ad)
    c.text((62, 92), metin, font=f, fill=(0, 0, 0, 90))
    c.text((60, 90), metin, font=f, fill=(255, 255, 255, 215))
    k.save(yol)


# ------------------------------------------------------------------ ana işlev
def stil_sec(rng, onceki_stiller=None):
    yasak = set((onceki_stiller or [])[:2])
    adaylar = [s for s in STILLER if s not in yasak] or list(STILLER)
    return rng.choice(adaylar)


def _sec_tekrarsiz(rng, liste, onceki):
    secenek = [x for x in liste if x != onceki] or liste
    return rng.choice(secenek)


def reklam_videosu(sahneler, firma_ad, ekran_metni, klasor, tohum, onceki_stiller=None, stil=None):
    """sahneler: [{"tur": "foto"|"video", "yol": dosya}] -> (mp4 baytları, bilgi dict)."""
    if not sahneler:
        raise RuntimeError("Video için sahne yok")
    rng = random.Random(tohum)
    stil = stil if stil in STILLER else stil_sec(rng, onceki_stiller)
    s = STILLER[stil]

    # Görselleri aç, vurgu rengini ilk fotoğraftan al
    acik = []
    for sh in sahneler:
        if sh["tur"] == "foto":
            with open(sh["yol"], "rb") as f:
                acik.append(("foto", gorsel.ac(f.read())))
        else:
            acik.append(("video", sh["yol"]))
    ilk_foto = next((x[1] for x in acik if x[0] == "foto"), None)
    vurgu = _vurgu_rengi(ilk_foto) if ilk_foto is not None else (212, 175, 105)

    # Sahne sırası: ilki sabit (en güçlü kare), kalanlar karıştırılır
    if len(acik) > 2:
        kalan = acik[1:]
        rng.shuffle(kalan)
        acik = [acik[0]] + kalan

    # Süre planı: toplam 9-20 sn
    sahne_sn = s["sahne_sn"] * rng.uniform(0.92, 1.1)
    cekimler = []  # (tur, kaynak, hareket)
    for tur, kaynak in acik:
        cekimler.append((tur, kaynak, None))
    T = s["gecis_sn"]
    toplam = lambda n, d: n * d - (n - 1) * T + 2.4  # noqa: E731  (kapanış dahil)
    if toplam(len(cekimler), sahne_sn) < 9 and any(t == "foto" for t, _, _ in cekimler):
        # Az fotoğraf: her fotoğrafa ikinci (detay) çekim ekle
        yeni = []
        for tur, kaynak, _ in cekimler:
            yeni.append((tur, kaynak, None))
            if tur == "foto" and s["hareketler"] != ["kart"]:
                yeni.append((tur, kaynak, rng.choice(["detay", "detay_alt"])))
        cekimler = yeni
    while len(cekimler) > 2 and toplam(len(cekimler), sahne_sn) > 20:
        if sahne_sn > 1.5:
            sahne_sn -= 0.1
        else:
            cekimler.pop()
    while toplam(len(cekimler), sahne_sn) < 9 and sahne_sn < 4.2:
        sahne_sn += 0.1

    # Sahneleri çiz
    parcalar, sureler = [], []
    son_hareket = None
    for i, (tur, kaynak, zorunlu) in enumerate(cekimler):
        sure = sahne_sn * rng.uniform(0.9, 1.12)
        if i == len(cekimler) - 1:
            sure += 2.4  # kapanış kartı son sahnenin üstüne gelir
        sure = max(sure, T + 0.6)
        cikis = os.path.join(klasor, f"sahne{i:02d}.mp4")
        if tur == "foto":
            hareket = zorunlu or _sec_tekrarsiz(rng, s["hareketler"], son_hareket)
            son_hareket = hareket
            _foto_sahnesi(kaynak, hareket, sure, s["yumusama"], cikis, rng)
        else:
            _video_sahnesi(kaynak, sure, cikis)
        parcalar.append(cikis)
        sureler.append(sure)

    # Geçişlerle birleştir
    girdiler, filtre = [], []
    for i, p in enumerate(parcalar):
        girdiler += ["-i", p]
        filtre.append(f"[{i}:v]settb=AVTB,fps={FPS},format=yuv420p,setsar=1[a{i}]")
    gecisler = []
    son = "a0"
    gecen = sureler[0]
    onceki_gecis = None
    for i in range(1, len(parcalar)):
        g = _sec_tekrarsiz(rng, s["gecisler"], onceki_gecis)
        onceki_gecis = g
        gecisler.append(g)
        ofset = gecen - T
        filtre.append(f"[{son}][a{i}]xfade=transition={g}:duration={T:.3f}:offset={ofset:.3f}[x{i}]")
        son = f"x{i}"
        gecen = ofset + sureler[i]
    govde = os.path.join(klasor, "govde.mp4")
    _ffmpeg(*girdiler, "-filter_complex", ";".join(filtre), "-map", f"[{son}]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", govde)
    toplam_sn = gecen

    # Yazılar
    baslik_duzen = rng.choice(s["baslik"])
    kapanis_duzen = rng.choice(s["kapanis"])
    cagri = rng.choice(KAPANIS_CAGRILARI)
    baslik = os.path.join(klasor, "baslik.png")
    kapanis = os.path.join(klasor, "kapanis.png")
    isaret = os.path.join(klasor, "isaret.png")
    _baslik_png((ekran_metni or "").strip(), baslik_duzen, vurgu, baslik)
    _kapanis_png(firma_ad or "", cagri, kapanis_duzen, vurgu, kapanis)
    _isaret_png(firma_ad or "", isaret)
    isaret_var = rng.random() < 0.5

    b_bas = 0.35
    b_son = min(3.6, toplam_sn - 3.2)
    k_bas = toplam_sn - 2.3
    zincir = [f"[0:v]{TONLAR[s['ton']]}"]
    if s["vinyet"]:
        zincir.append("vignette=angle=PI/5")
    if s["bant"]:
        zincir.append("drawbox=x=0:y=0:w=iw:h=150:color=black@1:t=fill,"
                      "drawbox=x=0:y=ih-150:w=iw:h=150:color=black@1:t=fill")
    filtre = [",".join(zincir) + "[t0]"]
    filtre.append(f"[1:v]format=rgba,fade=t=in:st={b_bas}:d=0.5:alpha=1,"
                  f"fade=t=out:st={b_son:.2f}:d=0.45:alpha=1[bas]")
    filtre.append(f"[2:v]format=rgba,fade=t=in:st={k_bas:.2f}:d=0.6:alpha=1[kap]")
    filtre.append(f"[t0][bas]overlay=x=0:y='if(lt(t,{b_bas}),70,max(0,70-70*(t-{b_bas})/0.55))'"
                  f":enable='lt(t,{b_son + 0.5:.2f})'[t1]")
    filtre.append(f"[t1][kap]overlay=x=0:y='if(lt(t,{k_bas:.2f}),60,max(0,60-60*(t-{k_bas:.2f})/0.6))'"
                  f":enable='gte(t,{k_bas:.2f})'[t2]")
    son = "t2"
    girdiler = ["-i", govde,
                "-loop", "1", "-t", f"{toplam_sn:.3f}", "-i", baslik,
                "-loop", "1", "-t", f"{toplam_sn:.3f}", "-i", kapanis]
    sira = 3
    if isaret_var:
        girdiler += ["-loop", "1", "-t", f"{toplam_sn:.3f}", "-i", isaret]
        filtre.append(f"[{sira}:v]format=rgba,fade=t=in:st={b_son:.2f}:d=0.5:alpha=1[isr]")
        filtre.append(f"[t2][isr]overlay=0:0:enable='between(t,{b_son:.2f},{k_bas:.2f})'[t3]")
        son = "t3"
        sira += 1

    # Müzik
    muzikler = sorted(glob.glob(os.path.join(MUZIK_KLASORU, "*.mp3"))
                      + glob.glob(os.path.join(MUZIK_KLASORU, "*.m4a"))
                      + glob.glob(os.path.join(MUZIK_KLASORU, "*.wav")))
    muzik = rng.choice(muzikler) if muzikler else None
    if muzik:
        girdiler += ["-stream_loop", "-1", "-i", muzik]
        filtre.append(f"[{sira}:a]atrim=0:{toplam_sn:.3f},asetpts=N/SR/TB,"
                      f"afade=t=in:st=0:d=0.6,afade=t=out:st={max(0.0, toplam_sn - 1.5):.2f}:d=1.5,"
                      f"volume=0.9[ses]")
    else:
        girdiler += ["-f", "lavfi", "-t", f"{toplam_sn:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        filtre.append(f"[{sira}:a]anull[ses]")

    cikis = os.path.join(klasor, "reklam.mp4")
    _ffmpeg(*girdiler, "-filter_complex", ";".join(filtre),
            "-map", f"[{son}]", "-map", "[ses]", "-t", f"{toplam_sn:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", cikis)
    with open(cikis, "rb") as f:
        veri = f.read()
    bilgi = {
        "kurgu": stil,
        "kurgu_tohum": tohum,
        "gecisler": gecisler,
        "baslik_duzeni": baslik_duzen,
        "kapanis_duzeni": kapanis_duzen,
        "muzik": os.path.basename(muzik) if muzik else None,
        "sure_sn": round(toplam_sn, 1),
    }
    return veri, bilgi
