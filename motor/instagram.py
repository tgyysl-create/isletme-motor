"""Instagram Content Publishing API ile paylaşım.
Hem 'Instagram Login' (IG... token, graph.instagram.com) hem
'Facebook Login' (EAA... token, graph.facebook.com) tokenlarını destekler."""
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from . import db
from .gunluk import log

SURUM = os.environ.get("IG_API_VERSION", "").strip() or "v25.0"


def _host(token):
    return "https://graph.facebook.com" if token.startswith("EAA") else "https://graph.instagram.com"


def _istek(yontem, token, yol, **params):
    params["access_token"] = token
    url = f"{_host(token)}/{SURUM}/{yol.lstrip('/')}"
    if yontem == "GET":
        r = requests.get(url, params=params, timeout=120)
    else:
        r = requests.post(url, data=params, timeout=300)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code >= 400 or "error" in j:
        hata = j.get("error", {})
        raise RuntimeError(f"Instagram: {hata.get('message') or r.text[:300]}")
    return j


def baglanti(firma_id):
    s = db.sec("firma_gizli", firma_id=f"eq.{firma_id}")
    if not s or not (s[0].get("ig_token") or "").strip():
        return None
    g = s[0]
    g["ig_token"] = g["ig_token"].strip()
    if not (g.get("ig_user_id") or "").strip():
        if g["ig_token"].startswith("EAA"):
            raise RuntimeError("Facebook tokenı için Instagram hesap ID'si girilmeli")
        me = _istek("GET", g["ig_token"], "me", fields="user_id,username")
        g["ig_user_id"] = str(me.get("user_id") or me.get("id"))
        db.guncelle("firma_gizli", {"firma_id": f"eq.{firma_id}"}, {"ig_user_id": g["ig_user_id"]})
        log(f"  Instagram hesabı bulundu: @{me.get('username')}")
    return g


def token_yenile(g):
    """Instagram Login tokenları ~60 gün geçerli; bitmeye 10 günden az kaldıysa yeniler."""
    token = g["ig_token"]
    if token.startswith("EAA"):
        return
    bitis = g.get("token_bitis")
    if bitis:
        b = datetime.fromisoformat(bitis.replace("Z", "+00:00"))
        if b - datetime.now(timezone.utc) > timedelta(days=10):
            return
    try:
        r = requests.get(
            "https://graph.instagram.com/refresh_access_token",
            params={"grant_type": "ig_refresh_token", "access_token": token},
            timeout=60,
        )
        j = r.json()
        if "access_token" in j:
            yeni_bitis = datetime.now(timezone.utc) + timedelta(seconds=int(j.get("expires_in", 5184000)))
            db.guncelle("firma_gizli", {"firma_id": f"eq.{g['firma_id']}"},
                        {"ig_token": j["access_token"], "token_bitis": yeni_bitis.isoformat()})
            g["ig_token"] = j["access_token"]
            log("  Instagram tokenı yenilendi")
    except Exception as e:  # noqa: BLE001
        log(f"  token yenilenemedi (önemli değil): {e}")


def _bekle(token, kapsayici, sure=600):
    bitis = time.time() + sure
    while time.time() < bitis:
        j = _istek("GET", token, kapsayici, fields="status_code,status")
        kod = j.get("status_code")
        if kod in ("FINISHED", "PUBLISHED"):
            return
        if kod in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram medya işlenemedi: {j.get('status')}")
        time.sleep(8)
    raise RuntimeError("Instagram medya işleme zaman aşımı")


def _kapsayici(token, ig, ai_mi, **params):
    if ai_mi:
        try:
            return _istek("POST", token, f"{ig}/media", is_ai_generated="true", **params)["id"]
        except RuntimeError as e:
            if "is_ai_generated" not in str(e):
                raise
    return _istek("POST", token, f"{ig}/media", **params)["id"]


def paylas(oge, g):
    token, ig = g["ig_token"], g["ig_user_id"]
    tur = oge["tur"]
    urller = [db.genel_url(y) for y in oge.get("cikti_yollari") or []]
    if not urller:
        raise RuntimeError("Paylaşılacak dosya yok")
    etiketler = " ".join(oge.get("hashtagler") or [])
    aciklama = (oge.get("aciklama") or "").strip()
    caption = (aciklama + ("\n\n" + etiketler if etiketler else "")).strip()[:2200]
    ai_mi = bool((oge.get("uretim") or {}).get("ai"))
    video = urller[0].lower().endswith(".mp4")

    if tur == "reels":
        kid = _kapsayici(token, ig, ai_mi, media_type="REELS", video_url=urller[0],
                         caption=caption, share_to_feed="true")
    elif tur == "hikaye":
        if video:
            kid = _kapsayici(token, ig, ai_mi, media_type="STORIES", video_url=urller[0])
        else:
            kid = _kapsayici(token, ig, ai_mi, media_type="STORIES", image_url=urller[0])
    elif tur == "karusel" and len(urller) > 1:
        cocuklar = [
            _istek("POST", token, f"{ig}/media", image_url=u, is_carousel_item="true")["id"]
            for u in urller[:10]
        ]
        for c in cocuklar:
            _bekle(token, c, 120)
        kid = _kapsayici(token, ig, ai_mi, media_type="CAROUSEL",
                         children=",".join(cocuklar), caption=caption)
    else:
        kid = _kapsayici(token, ig, ai_mi, image_url=urller[0], caption=caption)

    _bekle(token, kid)
    medya_id = _istek("POST", token, f"{ig}/media_publish", creation_id=kid)["id"]
    try:
        link = _istek("GET", token, medya_id, fields="permalink").get("permalink")
    except Exception:  # noqa: BLE001
        link = None
    return medya_id, link
