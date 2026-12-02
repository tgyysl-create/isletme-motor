"""Instagram istatistikleri (Metricool benzeri panel için).

Her bağlı işletme için:
  • hesap  (6 saatte bir): takipçi/takip/gönderi sayısı + günlük erişim, görüntülenme,
            etkileşim, yeni takipçi ve takipçilerin çevrimiçi olduğu saatler
  • medya  (3 saatte bir): son gönderi ve reels'lerin metrikleri, küçük resimler
  • hikâye (saatte bir)  : yayındaki hikâyelerin metrikleri (24 saat sonra API'den kalkar)
İlk bağlanmada son 30 günün günlük verisi geriye dönük doldurulur.
Yönetici uygulamasındaki "Şimdi güncelle" ig_senk.istek=true yapar, beklemeden çalışır.
"""
import io
from datetime import date, datetime, time as saat, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from . import db, instagram
from .gunluk import log

TR = ZoneInfo("Europe/Istanbul")
PASIFIK = ZoneInfo("America/Los_Angeles")  # Meta günlük verileri Pasifik saatine göre keser

HESAP_ARALIK = timedelta(hours=6)
MEDYA_ARALIK = timedelta(hours=3)
HIKAYE_ARALIK = timedelta(hours=1)
MEDYA_GUN = 45          # bu kadar günden yeni gönderilerin metrikleri tazelenir

# API metrik adı -> tablo sütunu
HESAP_METRIK = {
    "reach": "erisim",
    "views": "goruntulenme",
    "accounts_engaged": "etkilesen_hesap",
    "total_interactions": "toplam_etkilesim",
    "likes": "begeni",
    "comments": "yorum",
    "shares": "paylasim",
    "saves": "kaydetme",
    "profile_links_taps": "profil_tiklama",
}
MEDYA_METRIK = {
    "reach": "erisim",
    "views": "goruntulenme",
    "saved": "kaydetme",
    "shares": "paylasim",
    "total_interactions": "toplam_etkilesim",
    "likes": "begeni",
    "comments": "yorum",
}
HESAP_SUTUNLARI = list(HESAP_METRIK.values())

_desteklenmeyen = set()  # bu çalışmada hata veren hesap metrikleri


def _simdi():
    return datetime.now(timezone.utc)


def _zaman(s):
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00").replace("+0000", "+00:00"))


def _eski_mi(s, aralik):
    z = _zaman(s)
    return z is None or _simdi() - z >= aralik


def _upsert_gruplu(tablo, satirlar):
    """PostgREST toplu upsert'te tüm satırlar aynı sütunlara sahip olmalı."""
    gruplar = {}
    for s in satirlar:
        gruplar.setdefault(tuple(sorted(s)), []).append(s)
    for grup in gruplar.values():
        db.upsert(tablo, grup)


# ---------------------------------------------------------------- hesap

def _gun_araligi(gun: date):
    bas = datetime.combine(gun, saat(0), tzinfo=TR)
    return int(bas.timestamp()), int((bas + timedelta(days=1)).timestamp())


def _toplam_degerler(token, ig, metrikler, since, until):
    j = instagram._istek("GET", token, f"{ig}/insights", metric=",".join(metrikler),
                         period="day", metric_type="total_value", since=since, until=until)
    sonuc = {}
    for m in j.get("data", []):
        tv = m.get("total_value") or {}
        if "value" in tv:
            sonuc[m["name"]] = tv["value"]
    return sonuc


def _gun_metrikleri(token, ig, gun):
    since, until = _gun_araligi(gun)
    istenen = [m for m in HESAP_METRIK if m not in _desteklenmeyen]
    try:
        return _toplam_degerler(token, ig, istenen, since, until)
    except RuntimeError:
        pass
    # Biri desteklenmiyorsa tek tek dene, hata vereni bu çalışmada atla
    sonuc = {}
    for m in istenen:
        try:
            sonuc.update(_toplam_degerler(token, ig, [m], since, until))
        except RuntimeError as e:
            _desteklenmeyen.add(m)
            log(f"    metrik atlandı {m}: {str(e)[:120]}")
    return sonuc


def _zaman_serisi(token, ig, metrik, period, gun_sayisi):
    bitis = datetime.now(TR).replace(hour=0, minute=0, second=0, microsecond=0)
    bas = bitis - timedelta(days=min(gun_sayisi, 29))
    try:
        j = instagram._istek("GET", token, f"{ig}/insights", metric=metrik, period=period,
                             since=int(bas.timestamp()), until=int(bitis.timestamp()))
    except RuntimeError as e:
        log(f"    {metrik} alınamadı (100 takipçi altı hesaplarda yoktur): {str(e)[:120]}")
        return []
    degerler = []
    for m in j.get("data", []):
        degerler.extend(m.get("values") or [])
    return degerler


def _end_time_gun(s):
    """Meta end_time'ı günün BİTİŞİ (Pasifik gece yarısı); verinin ait olduğu gün bir öncekidir."""
    z = _zaman(s)
    return (z.astimezone(PASIFIK) - timedelta(hours=1)).date()


def hesap_senkron(firma_id, g, senk):
    token, ig = g["ig_token"], g["ig_user_id"]
    bilgi = instagram._istek("GET", token, ig,
                             fields="username,name,followers_count,follows_count,media_count,profile_picture_url")
    bugun = datetime.now(TR).date()
    gecmis = not senk.get("gecmis_dolduruldu")
    gun_sayisi = 30 if gecmis else 3   # Meta verileri 48 saate kadar gecikebiliyor

    satirlar = {}

    def satir(gun):
        return satirlar.setdefault(gun, {"firma_id": firma_id, "gun": gun.isoformat()})

    s = satir(bugun)
    s.update(takipci=bilgi.get("followers_count"), takip=bilgi.get("follows_count"),
             gonderi_sayisi=bilgi.get("media_count"))

    for i in range(1, gun_sayisi + 1):
        gun = bugun - timedelta(days=i)
        degerler = _gun_metrikleri(token, ig, gun)
        if degerler:
            r = satir(gun)
            for api, sutun in HESAP_METRIK.items():
                r[sutun] = degerler.get(api)
    # Bugünün (yarım gün) değerleri de görünsün
    degerler = _gun_metrikleri(token, ig, bugun)
    for api, sutun in HESAP_METRIK.items():
        s[sutun] = degerler.get(api)

    for v in _zaman_serisi(token, ig, "follower_count", "day", gun_sayisi):
        gun = _end_time_gun(v.get("end_time"))
        satir(gun)["yeni_takipci"] = v.get("value")

    for v in _zaman_serisi(token, ig, "online_followers", "lifetime", gun_sayisi):
        deger = v.get("value")
        if not isinstance(deger, dict) or not deger:
            continue
        gun = _end_time_gun(v.get("end_time"))
        tr_saat = {}
        for h, n in deger.items():
            yerel = datetime.combine(gun, saat(int(h)), tzinfo=PASIFIK).astimezone(TR)
            tr_saat[str(yerel.hour)] = n
        satir(gun)["cevrimici"] = tr_saat

    _upsert_gruplu("ig_hesap_gunluk", list(satirlar.values()))
    db.upsert("ig_senk", {
        "firma_id": firma_id,
        "kullanici_adi": bilgi.get("username"),
        "ad": bilgi.get("name"),
        "profil_resmi": bilgi.get("profile_picture_url"),
        "takipci": bilgi.get("followers_count"),
        "son_hesap": _simdi().isoformat(),
        "gecmis_dolduruldu": True,
    })
    log(f"  @{bilgi.get('username')}: {bilgi.get('followers_count')} takipçi, {len(satirlar)} gün")


# ---------------------------------------------------------------- medya

def _medya_metrikleri(token, mid, urun_turu):
    if urun_turu == "STORY":
        denemeler = [["reach", "views", "shares", "total_interactions", "replies"], ["reach", "views"], ["reach"]]
    else:
        tam = list(MEDYA_METRIK)
        if urun_turu == "REELS":
            tam.append("ig_reels_avg_watch_time")
        denemeler = [tam, ["reach", "saved", "shares", "total_interactions"], ["reach"]]
    for metrikler in denemeler:
        try:
            j = instagram._istek("GET", token, f"{mid}/insights", metric=",".join(metrikler))
        except RuntimeError:
            continue
        sonuc = {}
        for m in j.get("data", []):
            vals = m.get("values") or []
            if vals:
                sonuc[m["name"]] = vals[0].get("value")
            elif "total_value" in m:
                sonuc[m["name"]] = (m["total_value"] or {}).get("value")
        return sonuc
    return {}


def _kucuk_resim(firma_id, mid, url):
    if not url:
        return None
    try:
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        veri = r.content
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(veri)).convert("RGB")
            im.thumbnail((360, 360))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=80)
            veri = b.getvalue()
        except Exception:  # noqa: BLE001
            pass
        yol = f"ig/{firma_id}/{mid}.jpg"
        db.yukle("ciktilar", yol, veri, "image/jpeg")
        return yol
    except Exception as e:  # noqa: BLE001
        log(f"    küçük resim alınamadı {mid}: {e}")
        return None


def _medya_satiri(firma_id, token, m, urun_turu, resimli):
    mid = m["id"]
    mt = _medya_metrikleri(token, mid, urun_turu)
    satir = {
        "ig_media_id": mid,
        "firma_id": firma_id,
        "tur": m.get("media_type"),
        "urun_turu": urun_turu,
        "aciklama": (m.get("caption") or "")[:2000],
        "permalink": m.get("permalink"),
        "zaman": m.get("timestamp", "").replace("+0000", "+00:00") or None,
        "begeni": mt.get("likes", m.get("like_count")),
        "yorum": mt.get("comments", m.get("comments_count")),
        "kaydetme": mt.get("saved"),
        "paylasim": mt.get("shares"),
        "erisim": mt.get("reach"),
        "goruntulenme": mt.get("views"),
        "toplam_etkilesim": mt.get("total_interactions"),
        "izlenme_ort_sn": (mt["ig_reels_avg_watch_time"] / 1000) if mt.get("ig_reels_avg_watch_time") else None,
        "guncelleme": _simdi().isoformat(),
    }
    if mid not in resimli:
        yol = _kucuk_resim(firma_id, mid, m.get("thumbnail_url") or m.get("media_url"))
        if yol:
            satir["kucuk_resim"] = yol
    return satir


ALANLAR = "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count,media_url,thumbnail_url"


def medya_senkron(firma_id, g, senk):
    token, ig = g["ig_token"], g["ig_user_id"]
    ilk = senk.get("son_medya") is None
    sinir = _simdi() - timedelta(days=MEDYA_GUN if not ilk else 365)
    resimli = {r["ig_media_id"] for r in db.sec("ig_gonderiler", select="ig_media_id",
                                                firma_id=f"eq.{firma_id}", kucuk_resim="not.is.null")}
    satirlar = []
    j = instagram._istek("GET", token, f"{ig}/media", fields=ALANLAR, limit="50")
    sayfa = 0
    while True:
        bitti = False
        for m in j.get("data", []):
            z = _zaman(m.get("timestamp"))
            if z and z < sinir:
                bitti = True
                break
            urun = m.get("media_product_type") or "FEED"
            satirlar.append(_medya_satiri(firma_id, token, m, urun, resimli))
        sayfa += 1
        sonraki = (j.get("paging") or {}).get("next")
        if bitti or not sonraki or sayfa >= (4 if ilk else 1):
            break
        r = requests.get(sonraki, timeout=120)
        j = r.json()
        if "error" in j:
            break
    _upsert_gruplu("ig_gonderiler", satirlar)
    db.upsert("ig_senk", {"firma_id": firma_id, "son_medya": _simdi().isoformat()})
    log(f"  {len(satirlar)} gönderi güncellendi")


def hikaye_senkron(firma_id, g):
    token, ig = g["ig_token"], g["ig_user_id"]
    resimli = {r["ig_media_id"] for r in db.sec("ig_gonderiler", select="ig_media_id",
                                                firma_id=f"eq.{firma_id}", kucuk_resim="not.is.null")}
    j = instagram._istek("GET", token, f"{ig}/stories", fields=ALANLAR)
    satirlar = [_medya_satiri(firma_id, token, m, "STORY", resimli) for m in j.get("data", [])]
    _upsert_gruplu("ig_gonderiler", satirlar)
    db.upsert("ig_senk", {"firma_id": firma_id, "son_hikaye": _simdi().isoformat()})
    if satirlar:
        log(f"  {len(satirlar)} hikâye güncellendi")


# ---------------------------------------------------------------- ana adım

def calistir(sure_var):
    gizliler = [g for g in db.sec("firma_gizli", select="firma_id,ig_token,ig_user_id,token_bitis")
                if (g.get("ig_token") or "").strip()]
    if not gizliler:
        return
    senkler = {s["firma_id"]: s for s in db.sec("ig_senk")}
    # Önce "şimdi güncelle" istenenler
    gizliler.sort(key=lambda g: not (senkler.get(g["firma_id"]) or {}).get("istek"))
    for g0 in gizliler:
        if not sure_var(600):
            log("İstatistik: süre doldu, kalanlar sonraki çalışmada")
            return
        fid = g0["firma_id"]
        senk = senkler.get(fid) or {"firma_id": fid}
        istek = bool(senk.get("istek"))
        hesap = istek or _eski_mi(senk.get("son_hesap"), HESAP_ARALIK)
        medya = istek or _eski_mi(senk.get("son_medya"), MEDYA_ARALIK)
        hikaye = istek or _eski_mi(senk.get("son_hikaye"), HIKAYE_ARALIK)
        if not (hesap or medya or hikaye):
            continue
        log(f"İstatistik: {fid}")
        hatalar = []
        try:
            g = instagram.baglanti(fid)
            if not g:
                continue
            instagram.token_yenile(g)
            for gerek, ad, fn in ((hesap, "hesap", lambda: hesap_senkron(fid, g, senk)),
                                  (medya, "gönderiler", lambda: medya_senkron(fid, g, senk)),
                                  (hikaye, "hikâyeler", lambda: hikaye_senkron(fid, g))):
                if not gerek:
                    continue
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    log(f"  {ad} hatası: {e}")
                    hatalar.append(f"{ad}: {str(e)[:200]}")
        except Exception as e:  # noqa: BLE001
            log(f"  bağlantı hatası: {e}")
            hatalar.append(str(e)[:300])
        db.upsert("ig_senk", {"firma_id": fid, "istek": False,
                              "hata": " · ".join(hatalar) if hatalar else None})
