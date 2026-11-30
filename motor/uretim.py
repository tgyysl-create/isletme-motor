"""Plan öğelerinin görsel/video çıktısını üretir ve 'ciktilar' kovasına yükler."""
import io
import os
import shutil
import subprocess
import tempfile
import time

import requests

from . import ai, db, gorsel
from .gunluk import log

FPS = 30
KLING_BEKLEME_SN = int(os.environ.get("KLING_BEKLEME_SN", "900"))


class DahaSonra(Exception):
    """Üretim sürüyor (ör. Kling bekleniyor); bir sonraki çalışmada devam edilecek."""


def _ffmpeg(*args):
    komut = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    r = subprocess.run(komut, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg hatası: {r.stderr[-600:]}")


def _medya(medya_id):
    s = db.sec("medya", id=f"eq.{medya_id}")
    if not s:
        raise RuntimeError(f"Medya bulunamadı: {medya_id}")
    return s[0], db.indir("yuklemeler", s[0]["dosya_yolu"])


def _gorsel_uret(kaynak: bytes, tur: str, uretim: dict, ekran_metni) -> tuple[bytes, bool]:
    """(jpeg, ai_kullanildi_mi)"""
    g, y = gorsel.OLCULER[tur]
    ai_mi = False
    veri = kaynak
    if uretim.get("gorsel_modu") == "duzenle" and ai.openai_var():
        try:
            img = gorsel.ac(kaynak)
            img.thumbnail((1536, 1536))
            b = io.BytesIO()
            img.save(b, "PNG")
            veri = ai.openai_duzenle(b.getvalue(), uretim.get("gorsel_prompt", ""), dikey=(y > g * 1.5))
            ai_mi = True
        except Exception as e:  # noqa: BLE001
            log(f"  OpenAI düzenleme başarısız, orijinal kullanılıyor: {e}")
            veri = kaynak
    return gorsel.hazirla(veri, tur, ekran_metni), ai_mi


def _klasor(oge):
    return f"{oge['firma_id']}/{oge['id']}"


def _resim_ogesi(oge):
    tur = oge["tur"]
    uretim = oge.get("uretim") or {}
    ids = oge.get("kaynak_medya") or []
    if not ids:
        raise RuntimeError("Öğede medya yok")
    if tur != "karusel":
        ids = ids[:1]
    yollar, ai_mi = [], False
    rev = oge.get("revizyon") or 0
    for i, mid in enumerate(ids[:10]):
        m, veri = _medya(mid)
        if m["tur"] == "video":
            if tur == "hikaye":
                return _video_hikaye(oge, veri)
            continue  # karuselde videoyu atla
        metin = oge.get("ekran_metni") if i == 0 else None
        jpeg, a = _gorsel_uret(veri, tur, uretim, metin)
        ai_mi = ai_mi or a
        yol = f"{_klasor(oge)}/r{rev}_{i + 1}.jpg"
        db.yukle("ciktilar", yol, jpeg, "image/jpeg")
        yollar.append(yol)
    if not yollar:
        raise RuntimeError("Kullanılabilir fotoğraf yok")
    return yollar, ai_mi


# ------------------------------------------------------------------ video
def _parca_normallestir(giris, cikis, sure):
    _ffmpeg(
        "-i", giris, "-t", f"{sure:.2f}",
        "-vf", f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={FPS},format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", cikis,
    )


def _ken_burns(kare_jpeg_yolu, cikis, sure, yon):
    kare = int(sure * FPS)
    if yon % 2 == 0:
        z = "min(zoom+0.0012,1.15)"
    else:
        z = "if(eq(on,0),1.15,max(zoom-0.0012,1.0))"
    _ffmpeg(
        "-i", kare_jpeg_yolu,
        "-vf", (f"scale=2160:3840,zoompan=z='{z}':d={kare}:x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':s=1080x1920:fps={FPS},format=yuv420p"),
        "-frames:v", str(kare), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", cikis,
    )


def _video_birlestir(parca_yollari, ekran_metni, klasor) -> bytes:
    liste = os.path.join(klasor, "liste.txt")
    with open(liste, "w") as f:
        for p in parca_yollari:
            f.write(f"file '{p}'\n")
    ham = os.path.join(klasor, "ham.mp4")
    _ffmpeg("-f", "concat", "-safe", "0", "-i", liste, "-c", "copy", ham)

    cikis = os.path.join(klasor, "son.mp4")
    girdiler = ["-i", ham]
    if ekran_metni:
        yazi = os.path.join(klasor, "yazi.png")
        with open(yazi, "wb") as f:
            f.write(gorsel.yazi_png(1080, 1920, ekran_metni))
        girdiler += ["-i", yazi]
    girdiler += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    ses = "2:a" if ekran_metni else "1:a"
    filtre = ["-filter_complex", "[0:v][1:v]overlay=0:0[v]", "-map", "[v]"] if ekran_metni else ["-map", "0:v"]
    _ffmpeg(
        *girdiler, *filtre, "-map", ses, "-shortest",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", str(FPS), "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", cikis,
    )
    with open(cikis, "rb") as f:
        return f.read()


def _video_hikaye(oge, video_veri):
    with tempfile.TemporaryDirectory() as d:
        giris = os.path.join(d, "giris")
        with open(giris, "wb") as f:
            f.write(video_veri)
        parca = os.path.join(d, "p.mp4")
        _parca_normallestir(giris, parca, 15)
        sonuc = _video_birlestir([parca], oge.get("ekran_metni"), d)
    yol = f"{_klasor(oge)}/r{oge.get('revizyon') or 0}_hikaye.mp4"
    db.yukle("ciktilar", yol, sonuc, "video/mp4")
    return [yol], False


def _reels(oge):
    uretim = dict(oge.get("uretim") or {})
    parcalar = [dict(p) for p in uretim.get("video_parcalari") or []]
    if not parcalar:
        parcalar = [{"medya_id": mid, "sure_sn": 4, "hareket_promptu": ""}
                    for mid in (oge.get("kaynak_medya") or [])[:3]]
    if not parcalar:
        raise RuntimeError("Reels için medya yok")

    with tempfile.TemporaryDirectory() as d:
        kaynaklar = []
        for i, p in enumerate(parcalar):
            m, veri = _medya(p["medya_id"])
            kaynaklar.append((m, veri))

        # 1) Kling görevlerini başlat (henüz başlamadıysa)
        kling = ai.kling_var()
        degisti = False
        if kling:
            for i, p in enumerate(parcalar):
                m, veri = kaynaklar[i]
                if m["tur"] != "foto" or p.get("kling_gorev") or p.get("kling_hata"):
                    continue
                try:
                    kare = gorsel.jpeg(gorsel.oturt(gorsel.ac(veri), 1080, 1920))
                    p["kling_gorev"] = ai.kling_baslat(kare, p.get("hareket_promptu", ""), p.get("sure_sn", 4))
                    p["kling_baslangic"] = time.time()
                    log(f"  Kling görevi başladı: parça {i + 1}")
                except Exception as e:  # noqa: BLE001
                    p["kling_hata"] = str(e)[:300]
                    log(f"  Kling başlatılamadı, efektli fotoğraf kullanılacak: {e}")
                degisti = True
            if degisti:
                uretim["video_parcalari"] = parcalar
                db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {"uretim": uretim})

        # 2) Kling sonuçlarını bekle
        bitis = time.time() + KLING_BEKLEME_SN
        while kling:
            bekleyen = 0
            for p in parcalar:
                if p.get("kling_gorev") and not p.get("kling_url") and not p.get("kling_hata"):
                    durum, deger = ai.kling_durum(p["kling_gorev"])
                    if durum == "tamam":
                        p["kling_url"] = deger
                    elif durum == "hata":
                        p["kling_hata"] = str(deger)[:300]
                        log(f"  Kling parçası başarısız: {deger}")
                    else:
                        bekleyen += 1
            if not bekleyen:
                break
            if time.time() > bitis:
                uretim["video_parcalari"] = parcalar
                db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {"uretim": uretim})
                raise DahaSonra(f"{bekleyen} Kling parçası hâlâ hazırlanıyor")
            time.sleep(20)

        # 3) Parçaları hazırla
        yollar, ai_mi = [], False
        for i, p in enumerate(parcalar):
            m, veri = kaynaklar[i]
            sure = float(p.get("sure_sn") or 4)
            cikis = os.path.join(d, f"parca{i}.mp4")
            if p.get("kling_url"):
                ham = os.path.join(d, f"kling{i}.mp4")
                with open(ham, "wb") as f:
                    f.write(requests.get(p["kling_url"], timeout=300).content)
                _parca_normallestir(ham, cikis, sure)
                ai_mi = True
            elif m["tur"] == "video":
                ham = os.path.join(d, f"video{i}")
                with open(ham, "wb") as f:
                    f.write(veri)
                _parca_normallestir(ham, cikis, sure)
            else:
                kare = os.path.join(d, f"kare{i}.jpg")
                with open(kare, "wb") as f:
                    f.write(gorsel.jpeg(gorsel.oturt(gorsel.ac(veri), 1080, 1920), 95))
                _ken_burns(kare, cikis, sure, i)
            yollar.append(cikis)

        sonuc = _video_birlestir(yollar, oge.get("ekran_metni"), d)

    uretim["video_parcalari"] = parcalar
    uretim["ai"] = ai_mi
    db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {"uretim": uretim})
    yol = f"{_klasor(oge)}/r{oge.get('revizyon') or 0}_reels.mp4"
    db.yukle("ciktilar", yol, sonuc, "video/mp4")
    return [yol], ai_mi


def oge_uret(oge):
    if not shutil.which("ffmpeg") and oge["tur"] == "reels":
        raise RuntimeError("ffmpeg bulunamadı")
    if oge["tur"] == "reels":
        yollar, ai_mi = _reels(oge)
    else:
        yollar, ai_mi = _resim_ogesi(oge)
    uretim = dict(oge.get("uretim") or {})
    # Kling bilgileri _reels içinde güncellendi; tekrar okuyup ai bayrağını ekle
    guncel = db.sec("plan_ogeleri", id=f"eq.{oge['id']}", select="uretim")
    if guncel:
        uretim = guncel[0].get("uretim") or uretim
    uretim["ai"] = bool(ai_mi)
    db.guncelle(
        "plan_ogeleri",
        {"id": f"eq.{oge['id']}", "durum": "eq.uretiliyor"},
        {"cikti_yollari": yollar, "durum": "onay_bekliyor", "uretim": uretim, "hata": None},
    )
    log(f"  üretildi: {len(yollar)} dosya")
