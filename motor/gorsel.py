"""Görsel hazırlama: Instagram ölçülerine oturtma ve yazı basma (Pillow)."""
import io
import textwrap

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

OLCULER = {
    "gonderi": (1080, 1350),   # 4:5
    "karusel": (1080, 1350),
    "hikaye": (1080, 1920),    # 9:16
    "reels": (1080, 1920),
}

_FONT_YOLLARI = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def font(boyut):
    for y in _FONT_YOLLARI:
        try:
            return ImageFont.truetype(y, boyut)
        except OSError:
            continue
    return ImageFont.load_default(boyut)


def ac(veri: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(veri))
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def jpeg(img: Image.Image, kalite=92) -> bytes:
    b = io.BytesIO()
    img.convert("RGB").save(b, "JPEG", quality=kalite, optimize=True)
    return b.getvalue()


def kucult(veri: bytes, en_fazla=1024) -> bytes:
    """Claude'a göndermek için küçük JPEG."""
    img = ac(veri)
    img.thumbnail((en_fazla, en_fazla))
    return jpeg(img, 85)


def _duz_fon_rengi(img: Image.Image):
    """Fotoğrafın kenarları tek renkse (stüdyo/beyaz fon) o rengi döndürür, değilse None."""
    k = img.resize((100, 100))
    px = k.load()
    kenar = [px[x, 0] for x in range(100)] + [px[x, 99] for x in range(100)]
    kenar += [px[0, y] for y in range(100)] + [px[99, y] for y in range(100)]
    ort = tuple(sum(p[i] for p in kenar) // len(kenar) for i in range(3))
    sapma = max(
        (sum((p[i] - ort[i]) ** 2 for p in kenar) / len(kenar)) ** 0.5 for i in range(3)
    )
    return ort if sapma < 12 else None


def oturt(img: Image.Image, g: int, y: int) -> Image.Image:
    """Görseli hedef ölçüye yerleştirir.
    Oran yakınsa kırpar; çok farklıysa bulanık arka plan üstüne tamamını sığdırır
    (ürün kesilmesin diye)."""
    hedef = g / y
    kaynak = img.width / img.height
    if abs(kaynak / hedef - 1) < 0.12:
        return ImageOps.fit(img, (g, y), Image.LANCZOS, centering=(0.5, 0.45))
    duz = _duz_fon_rengi(img)
    if duz is not None:
        arka = Image.new("RGB", (g, y), duz)
    else:
        arka = ImageOps.fit(img, (g, y), Image.LANCZOS).filter(ImageFilter.GaussianBlur(45))
        arka = Image.blend(arka, Image.new("RGB", (g, y), (245, 245, 245)), 0.25)
    on = img.copy()
    on.thumbnail((g, y), Image.LANCZOS)
    arka.paste(on, ((g - on.width) // 2, (y - on.height) // 2))
    return arka


def _sar(metin, f, max_genislik, cizici):
    """Metni piksel genişliğine göre satırlara böler."""
    kelimeler = metin.split()
    satirlar, simdiki = [], ""
    for k in kelimeler:
        deneme = (simdiki + " " + k).strip()
        if cizici.textlength(deneme, font=f) <= max_genislik:
            simdiki = deneme
        else:
            if simdiki:
                satirlar.append(simdiki)
            simdiki = k
    if simdiki:
        satirlar.append(simdiki)
    return satirlar or [metin]


def yazi_katmani(g: int, y: int, metin: str, dikey: bool) -> Image.Image:
    """Saydam RGBA katman. Gönderide altta koyu geçiş + beyaz yazı,
    hikaye/reels'te alt-orta bölgede yarı saydam kutu içinde yazı."""
    katman = Image.new("RGBA", (g, y), (0, 0, 0, 0))
    if not metin or not metin.strip():
        return katman
    metin = metin.strip()
    c = ImageDraw.Draw(katman)
    boyut = int(g * (0.072 if dikey else 0.064))
    f = font(boyut)
    max_gen = int(g * 0.80)
    satirlar = _sar(metin, f, max_gen, c)
    while len(satirlar) > 3 and boyut > 30:
        boyut -= 4
        f = font(boyut)
        satirlar = _sar(metin, f, max_gen, c)
    satir_y = int(boyut * 1.25)
    blok_y = satir_y * len(satirlar)

    if dikey:
        # Instagram arayüzünün altına/üstüne denk gelmesin: %62 civarı
        ust = int(y * 0.62) - blok_y // 2
        genislik = max(c.textlength(s, font=f) for s in satirlar)
        pad = int(boyut * 0.55)
        kutu = [
            (g - genislik) // 2 - pad,
            ust - pad,
            (g + genislik) // 2 + pad,
            ust + blok_y + pad // 2,
        ]
        c.rounded_rectangle(kutu, radius=int(boyut * 0.5), fill=(0, 0, 0, 150))
    else:
        # Alt kısımda yumuşak koyu geçiş
        gecis_y = int(y * 0.38)
        for i in range(gecis_y):
            a = int(185 * (i / gecis_y) ** 1.6)
            c.line([(0, y - gecis_y + i), (g, y - gecis_y + i)], fill=(0, 0, 0, a))
        ust = y - int(y * 0.07) - blok_y

    for i, s in enumerate(satirlar):
        gen = c.textlength(s, font=f)
        x = (g - gen) / 2
        yy = ust + i * satir_y
        c.text((x + 2, yy + 2), s, font=f, fill=(0, 0, 0, 120))
        c.text((x, yy), s, font=f, fill=(255, 255, 255, 255))
    return katman


def hazirla(veri: bytes, tur: str, ekran_metni: str | None) -> bytes:
    g, y = OLCULER[tur]
    img = oturt(ac(veri), g, y)
    if ekran_metni:
        rgba = img.convert("RGBA")
        rgba.alpha_composite(yazi_katmani(g, y, ekran_metni, dikey=(y > g * 1.5)))
        img = rgba.convert("RGB")
    return jpeg(img)


def yazi_png(g, y, metin) -> bytes:
    b = io.BytesIO()
    yazi_katmani(g, y, metin, dikey=True).save(b, "PNG")
    return b.getvalue()
