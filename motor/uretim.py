"""Plan öğelerinin görsel/video çıktısını üretir ve 'ciktilar' kovasına yükler."""
import io
import os
import random
import shutil
import subprocess
import tempfile
import time

import requests

from . import ai, db, gorsel, kurgu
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


def _gorsel_uret(kaynak: bytes, tur: str, uretim: dict, ekran_metni, onbellek_yolu=None) -> tuple[bytes, bool]:
    """(jpeg, ai_kullanildi_mi). AI ile işlenen temiz görsel (yazısız) onbellek_yolu'na da kaydedilir;
    Reels kurgusu aynı işlenmiş fotoğrafı tekrar para harcamadan kullanır."""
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
            if onbellek_yolu:
                try:
                    db.yukle("ciktilar", onbellek_yolu, gorsel.jpeg(gorsel.ac(veri), 94), "image/jpeg")
                except Exception as e:  # noqa: BLE001
                    log(f"  işlenmiş görsel önbelleğe yazılamadı: {e}")
        except Exception as e:  # noqa: BLE001
            log(f"  OpenAI düzenleme başarısız, orijinal kullanılıyor: {e}")
            veri = kaynak
    return gorsel.hazirla(veri, tur, ekran_metni), ai_mi


def _klasor(oge):
    return f"{oge['firma_id']}/{oge['id']}"


def _onbellek_yolu(oge, medya_id):
    """Aynı istekteki öğeler aynı fotoğrafın işlenmiş halini paylaşır."""
    return f"{oge['firma_id']}/islenmis/{oge.get('istek_id') or oge['id']}/{medya_id}.jpg"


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
        jpeg, a = _gorsel_uret(veri, tur, uretim, metin, _onbellek_yolu(oge, mid))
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


def _islenmis_foto(oge, medya_id, ham: bytes, uretim: dict) -> tuple[bytes, bool]:
    """Reels için fotoğrafın işlenmiş (mankene giydirilmiş/iyileştirilmiş) hali.
    Önce aynı istekte üretilmiş olanı kullanır; yoksa ve öğe 'duzenle' modundaysa üretir."""
    yol = _onbellek_yolu(oge, medya_id)
    try:
        return db.indir("ciktilar", yol), True
    except Exception:  # noqa: BLE001
        pass
    if uretim.get("gorsel_modu") == "duzenle" and ai.openai_var():
        try:
            img = gorsel.ac(ham)
            img.thumbnail((1536, 1536))
            b = io.BytesIO()
            img.save(b, "PNG")
            veri = ai.openai_duzenle(b.getvalue(), uretim.get("gorsel_prompt", ""), dikey=True)
            jpeg = gorsel.jpeg(gorsel.ac(veri), 94)
            try:
                db.yukle("ciktilar", yol, jpeg, "image/jpeg")
            except Exception:  # noqa: BLE001
                pass
            return jpeg, True
        except Exception as e:  # noqa: BLE001
            log(f"  Reels fotoğrafı işlenemedi, orijinali kullanılıyor: {e}")
    return ham, False


def _onceki_kurgular(oge):
    stiller = []
    kendi = (oge.get("uretim") or {}).get("kurgu")
    if kendi:
        stiller.append(kendi)
    try:
        for s in db.sec("plan_ogeleri", select="uretim", firma_id=f"eq.{oge['firma_id']}",
                        tur="eq.reels", id=f"neq.{oge['id']}", order="guncelleme.desc", limit="4"):
            k = (s.get("uretim") or {}).get("kurgu")
            if k and k not in stiller:
                stiller.append(k)
    except Exception:  # noqa: BLE001
        pass
    return stiller


def _firma_adi(firma_id):
    try:
        return (db.sec("firmalar", id=f"eq.{firma_id}", select="ad") or [{}])[0].get("ad") or ""
    except Exception:  # noqa: BLE001
        return ""


def _kurgula(oge, uretim, sahneler, d):
    veri, bilgi = kurgu.reklam_videosu(
        sahneler,
        _firma_adi(oge["firma_id"]),
        oge.get("ekran_metni"),
        d,
        tohum=random.randrange(1 << 30),
        onceki_stiller=_onceki_kurgular(oge),
    )
    uretim.update(bilgi)
    log(f"  kurgu: {bilgi['kurgu']} · {bilgi['sure_sn']} sn · geçişler {', '.join(bilgi['gecisler'])}")
    return veri


def _reels(oge):
    uretim = dict(oge.get("uretim") or {})

    # A) Yöneticinin yüklediği hazır (işlenmiş) fotoğraflardan reklam videosu
    hazir = [y for y in uretim.get("video_kaynaklari") or [] if y]
    if hazir:
        with tempfile.TemporaryDirectory() as d:
            sahneler = []
            for i, y in enumerate(hazir):
                uzanti = y.rsplit(".", 1)[-1].lower() if "." in y else "jpg"
                yerel = os.path.join(d, f"kaynak{i}.{uzanti}")
                with open(yerel, "wb") as f:
                    f.write(db.indir("ciktilar", y))
                sahneler.append({"tur": "video" if uzanti in ("mp4", "mov", "webm") else "foto", "yol": yerel})
            sonuc = _kurgula(oge, uretim, sahneler, d)
        db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {"uretim": uretim})
        yol = f"{_klasor(oge)}/r{oge.get('revizyon') or 0}_{int(time.time())}_reels.mp4"
        db.yukle("ciktilar", yol, sonuc, "video/mp4")
        return [yol], bool(uretim.get("ai", True))

    # B) Plandaki medyalardan: önce fotoğraflar işlenir, sonra (varsa) Kling ile hareketlendirilir
    parcalar = [dict(p) for p in uretim.get("video_parcalari") or []]
    if not parcalar:
        parcalar = [{"medya_id": mid, "sure_sn": 3, "hareket_promptu": ""}
                    for mid in (oge.get("kaynak_medya") or [])[:5]]
    if not parcalar:
        raise RuntimeError("Reels için medya yok")

    with tempfile.TemporaryDirectory() as d:
        kaynaklar, ai_mi = [], False
        for p in parcalar:
            m, veri = _medya(p["medya_id"])
            if m["tur"] == "foto":
                veri, a = _islenmis_foto(oge, p["medya_id"], veri, uretim)
                ai_mi = ai_mi or a
            kaynaklar.append((m, veri))

        # 1) Kling görevlerini başlat (henüz başlamadıysa) — işlenmiş fotoğraftan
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

        # 3) Sahneleri hazırla ve reklam kurgusuna ver
        sahneler = []
        for i, p in enumerate(parcalar):
            m, veri = kaynaklar[i]
            if p.get("kling_url"):
                yerel = os.path.join(d, f"kling{i}.mp4")
                try:
                    with open(yerel, "wb") as f:
                        f.write(requests.get(p["kling_url"], timeout=300).content)
                    sahneler.append({"tur": "video", "yol": yerel})
                    ai_mi = True
                    continue
                except Exception as e:  # noqa: BLE001
                    log(f"  Kling videosu indirilemedi, fotoğraf kullanılıyor: {e}")
            if m["tur"] == "video":
                yerel = os.path.join(d, f"video{i}")
                with open(yerel, "wb") as f:
                    f.write(veri)
                sahneler.append({"tur": "video", "yol": yerel})
            else:
                yerel = os.path.join(d, f"foto{i}.jpg")
                with open(yerel, "wb") as f:
                    f.write(veri)
                sahneler.append({"tur": "foto", "yol": yerel})
        sonuc = _kurgula(oge, uretim, sahneler, d)

    uretim["video_parcalari"] = parcalar
    uretim["ai"] = ai_mi
    db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {"uretim": uretim})
    yol = f"{_klasor(oge)}/r{oge.get('revizyon') or 0}_{int(time.time())}_reels.mp4"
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
