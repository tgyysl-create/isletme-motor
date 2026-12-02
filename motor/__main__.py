"""İşletme Stüdyo iş motoru.

Her çalışmada sırayla:
  1. Saati gelen onaylı öğeleri Instagram'da paylaşır
  2. Reddedilen öğeleri Claude'a düzelttirir
  3. Müşterinin yeni yüklediği fotoğraflardan otomatik istek açar (manuel mod)
  4. Sıradaki istekleri Claude'a planlatır
  4. Planlanan öğelerin görsel/videolarını üretir
  5. Biten istekleri 'tamam' yapar
  6. (Süre kaldıysa) tekrar paylaşım kontrolü
"""
import math
import os
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import db, instagram, planlama, saglik, uretim
from .gunluk import log

BASLANGIC = time.time()
SURE_SINIRI_SN = int(os.environ.get("SURE_SINIRI_DK", "40")) * 60


def sure_var(pay_sn=0):
    return time.time() - BASLANGIC < SURE_SINIRI_SN - pay_sn


def kisa_hata(e):
    return str(e)[:500]


def paylasimlar():
    simdi = datetime.now(timezone.utc).isoformat()
    ogeler = db.sec("plan_ogeleri", durum="eq.onaylandi",
                    planlanan_zaman=f"lte.{simdi}", order="planlanan_zaman.asc", limit="25")
    if not ogeler:
        return
    log(f"Paylaşım: {len(ogeler)} öğe")
    baglantilar = {}
    for oge in ogeler:
        fid = oge["firma_id"]
        try:
            if fid not in baglantilar:
                g = instagram.baglanti(fid)
                if g:
                    instagram.token_yenile(g)
                baglantilar[fid] = g
            g = baglantilar[fid]
            if not g:
                db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}", "durum": "eq.onaylandi"},
                            {"durum": "hata", "hata": "Bu işletmenin Instagram bağlantısı yok. "
                             "İşletme ayarlarından token girin, sonra 'Tekrar dene'ye basın."})
                continue
            alinan = db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}", "durum": "eq.onaylandi"},
                                 {"durum": "paylasiliyor"})
            if not alinan:
                continue  # bu arada geri çekilmiş
            log(f"  paylaşılıyor: {oge['tur']} {oge['id']}")
            medya_id, link = instagram.paylas(oge, g)
            db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, {
                "durum": "paylasildi",
                "ig_media_id": medya_id,
                "ig_permalink": link,
                "paylasim_zamani": datetime.now(timezone.utc).isoformat(),
                "hata": None,
            })
            log(f"  paylaşıldı: {link}")
        except Exception as e:  # noqa: BLE001
            log(f"  paylaşım hatası: {e}")
            db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"},
                        {"durum": "hata", "hata": f"Paylaşım: {kisa_hata(e)}"})


def revizyonlar():
    for oge in db.sec("plan_ogeleri", durum="eq.reddedildi", order="guncelleme.asc", limit="10"):
        if not sure_var(300):
            return
        log(f"Revizyon: {oge['id']}")
        try:
            planlama.revize_et(oge)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"},
                        {"durum": "hata", "hata": f"Revizyon: {kisa_hata(e)}"})


TR = timezone(timedelta(hours=3))
YUKLEME_BEKLEME_SN = 90  # müşteri birkaç fotoğrafı art arda yükler; son yüklemeden sonra bu kadar beklenir
OTO_ISTEK_METNI = (
    "Müşteri {n} yeni fotoğraf yükledi. Bu fotoğrafların hepsini kullanarak dengeli bir paylaşım planı hazırla: "
    "fotoğraf sayısına göre gönderi ve hikaye, uygunsa 1 reels. Müşterinin fotoğraf notlarını dikkate al."
)


def _zaman(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def musteri_yuklemeleri():
    """Müşteri uygulamasından gelen yeni fotoğraflar için kendiliğinden (manuel modda) istek açar."""
    try:
        musteriler = [m["id"] for m in db.sec("profiller", rol="eq.musteri", select="id")]
        if not musteriler:
            return
        filtre = dict(oto_islendi="eq.false", yukleyen=f"in.({','.join(musteriler)})",
                      select="id,firma_id,yukleyen,olusturma", order="olusturma.asc")
        bekleyen = db.sec("medya", **filtre)
    except Exception as e:  # noqa: BLE001
        log(f"Müşteri yüklemeleri atlandı (SQL kurulumu yapıldı mı?): {e}")
        return
    if not bekleyen:
        return
    simdi = datetime.now(timezone.utc)
    en_yeni = max(_zaman(m["olusturma"]) for m in bekleyen)
    yas = (simdi - en_yeni).total_seconds()
    if yas < YUKLEME_BEKLEME_SN:
        bekle = min(YUKLEME_BEKLEME_SN - yas + 2, 120)
        log(f"Müşteri yüklemesi sürüyor, {int(bekle)} sn bekleniyor")
        time.sleep(bekle)
        bekleyen = db.sec("medya", **filtre)

    firmalar = {}
    for m in bekleyen:
        firmalar.setdefault(m["firma_id"], []).append(m)
    simdi = datetime.now(timezone.utc)
    for fid, liste in firmalar.items():
        if (simdi - max(_zaman(m["olusturma"]) for m in liste)).total_seconds() < YUKLEME_BEKLEME_SN - 15:
            continue  # bu işletmede yükleme hâlâ sürüyor; sonraki çalışmada
        alinan = db.guncelle("medya", {"id": f"in.({','.join(m['id'] for m in liste)})", "oto_islendi": "eq.false"},
                             {"oto_islendi": True})
        if not alinan:
            continue
        ids = [m["id"] for m in alinan]
        bugun = datetime.now(TR).date()
        gun = max(2, min(7, math.ceil(len(ids) / 2)))
        db.ekle("istekler", {
            "firma_id": fid,
            "metin": OTO_ISTEK_METNI.format(n=len(ids)),
            "secili_medya": ids,
            "turler": {"hepsi": True},
            "zaman_modu": "aralik",
            "mod": "manuel",
            "baslangic": (bugun + timedelta(days=1)).isoformat(),
            "bitis": (bugun + timedelta(days=gun)).isoformat(),
            "olusturan": liste[-1]["yukleyen"],
        })
        log(f"Müşteri yüklemesinden istek açıldı: firma {fid}, {len(ids)} medya")


def planlamalar():
    for istek in db.sec("istekler", durum="eq.bekliyor", order="olusturma.asc", limit="5"):
        if not sure_var(600):
            return
        alinan = db.guncelle("istekler", {"id": f"eq.{istek['id']}", "durum": "eq.bekliyor"},
                             {"durum": "planlaniyor", "hata": None})
        if not alinan:
            continue
        log(f"Planlama: istek {istek['id']}")
        try:
            planlama.istek_isle(alinan[0])
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            db.guncelle("istekler", {"id": f"eq.{istek['id']}"},
                        {"durum": "hata", "hata": kisa_hata(e)})


def uretimler():
    ogeler = db.sec("plan_ogeleri", durum="eq.uretiliyor", order="planlanan_zaman.asc", limit="40")
    # Önce resimler (hızlı), sonra videolar
    ogeler.sort(key=lambda o: o["tur"] == "reels")
    for oge in ogeler:
        if not sure_var(240 if oge["tur"] != "reels" else 900):
            log("Süre doldu, kalan üretim sonraki çalışmaya kaldı")
            return
        log(f"Üretim: {oge['tur']} {oge['id']}")
        try:
            uretim.oge_uret(oge)
        except uretim.DahaSonra as e:
            log(f"  {e} — sonraki çalışmada devam")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"},
                        {"durum": "hata", "hata": f"Üretim: {kisa_hata(e)}"})


def istek_tamamla():
    for istek in db.sec("istekler", durum="eq.uretiliyor", select="id"):
        kalan = db.sec("plan_ogeleri", select="id", istek_id=f"eq.{istek['id']}",
                       durum="eq.uretiliyor", limit="1")
        if not kalan:
            db.guncelle("istekler", {"id": f"eq.{istek['id']}"}, {"durum": "tamam"})
            log(f"İstek tamamlandı: {istek['id']}")


def main():
    log("Motor başladı")
    saglik.kalp_atisi()
    try:
        saglik.kontrol()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    for adim in (paylasimlar, revizyonlar, musteri_yuklemeleri, planlamalar, uretimler, istek_tamamla, paylasimlar):
        try:
            adim()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    log(f"Motor bitti ({int(time.time() - BASLANGIC)} sn)")


if __name__ == "__main__":
    main()
