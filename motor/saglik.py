"""Bağlantı kontrolleri: her servisin anahtarı çalışıyor mu, kalan kredi ne kadar.
Sonuçlar 'baglanti_durumu' tablosuna yazılır; yönetici uygulamasındaki
Bağlantılar ekranı bu tabloyu gösterir. Anahtarlar hiçbir zaman tabloya yazılmaz."""
import time
from datetime import datetime, timedelta, timezone

import requests

from . import ai, db
from .gunluk import log

KONTROL_ARALIGI = timedelta(minutes=60)


def _yaz(servis, ad, durum, mesaj, kalan=None):
    db.upsert("baglanti_durumu", {
        "servis": servis, "ad": ad, "durum": durum, "mesaj": (mesaj or "")[:300],
        "kalan": kalan, "son_kontrol": datetime.now(timezone.utc).isoformat(),
    })


def kalp_atisi():
    """Motorun çalıştığını gösterir (her çalışmada)."""
    try:
        _yaz("motor", "Motor (GitHub Actions)", "ok", "Çalışıyor")
    except Exception as e:  # noqa: BLE001
        log(f"Kalp atışı yazılamadı (tablo yok mu?): {e}")


def _claude():
    if not ai.ANTHROPIC_KEY:
        return "eksik", "ANTHROPIC_API_KEY girilmemiş", None
    r = requests.get("https://api.anthropic.com/v1/models", timeout=30,
                     headers={"x-api-key": ai.ANTHROPIC_KEY, "anthropic-version": "2023-06-01"})
    if r.status_code == 200:
        return "ok", f"Anahtar geçerli · model {ai.CLAUDE_MODEL}", None
    return "hata", f"{r.status_code}: {r.text[:200]}", None


def _openai():
    if not ai.OPENAI_KEY:
        return "eksik", "OPENAI_API_KEY girilmemiş (sadece otomatik mod için)", None
    r = requests.get("https://api.openai.com/v1/models", timeout=30,
                     headers={"Authorization": f"Bearer {ai.OPENAI_KEY}"})
    if r.status_code == 200:
        return "ok", f"Anahtar geçerli · {ai.OPENAI_IMAGE_MODEL}", None
    return "hata", f"{r.status_code}: {r.text[:200]}", None


def _kling():
    if not ai.kling_var():
        return "eksik", "KLING anahtarları girilmemiş (sadece otomatik video için)", None
    simdi = int(time.time() * 1000)
    r = requests.get(f"{ai.KLING_BASE}/account/costs", timeout=30, headers=ai._kling_basliklar(),
                     params={"start_time": simdi - 90 * 86400 * 1000, "end_time": simdi})
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code >= 400 or j.get("code", 0) != 0:
        return "hata", f"{r.status_code}: {(j.get('message') or r.text)[:200]}", None
    paketler = [p for p in (j.get("data") or {}).get("resource_pack_subscribe_infos", [])
                if p.get("status") in (None, "online")]
    if not paketler:
        return "uyari", "Anahtar geçerli ama aktif kredi paketi yok", "0 kredi"
    kalan = sum(float(p.get("remaining_quantity") or 0) for p in paketler)
    toplam = sum(float(p.get("total_quantity") or 0) for p in paketler)
    return ("ok" if kalan > 0 else "uyari"), f"{len(paketler)} aktif paket", f"{kalan:g} / {toplam:g} kredi"


def _instagram_hepsi():
    firmalar = {f["id"]: f.get("ad") or "İşletme" for f in db.sec("firmalar", select="id,ad")}
    for g in db.sec("firma_gizli"):
        ad = firmalar.get(g["firma_id"], "İşletme")
        servis = f"instagram:{g['firma_id']}"
        token = (g.get("ig_token") or "").strip()
        if not token:
            _yaz(servis, f"Instagram · {ad}", "eksik", "Token girilmemiş")
            continue
        try:
            host = "https://graph.facebook.com" if token.startswith("EAA") else "https://graph.instagram.com"
            yol = g.get("ig_user_id") if token.startswith("EAA") and g.get("ig_user_id") else "me"
            r = requests.get(f"{host}/v25.0/{yol}", timeout=30,
                             params={"fields": "username", "access_token": token})
            j = r.json()
            if r.status_code >= 400 or "error" in j:
                _yaz(servis, f"Instagram · {ad}", "hata", (j.get("error") or {}).get("message", r.text[:200]))
                continue
            kalan = None
            durum = "ok"
            if g.get("token_bitis"):
                gun = (datetime.fromisoformat(g["token_bitis"].replace("Z", "+00:00"))
                       - datetime.now(timezone.utc)).days
                kalan = f"Token {gun} gün geçerli"
                if gun < 7:
                    durum = "uyari"
            _yaz(servis, f"Instagram · {ad}", durum, f"@{j.get('username', '?')} bağlı", kalan)
        except Exception as e:  # noqa: BLE001
            _yaz(servis, f"Instagram · {ad}", "hata", str(e))


def kontrol(zorla=False):
    """Saatte bir (veya uygulamadan 'Şimdi kontrol et' istenince) tüm bağlantıları dener."""
    try:
        son = db.sec("baglanti_durumu", servis="eq.claude", select="son_kontrol,istek")
    except Exception as e:  # noqa: BLE001
        log(f"Bağlantı kontrolü atlandı: {e}")
        return
    if son and not zorla and not son[0].get("istek"):
        t = datetime.fromisoformat(son[0]["son_kontrol"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) - t < KONTROL_ARALIGI:
            return
    log("Bağlantı kontrolü")
    for servis, ad, fn in (("claude", "Claude (planlama)", _claude),
                           ("openai", "OpenAI (görsel)", _openai),
                           ("kling", "Kling (video)", _kling)):
        try:
            durum, mesaj, kalan = fn()
        except Exception as e:  # noqa: BLE001
            durum, mesaj, kalan = "hata", str(e), None
        _yaz(servis, ad, durum, mesaj, kalan)
    db.guncelle("baglanti_durumu", {"istek": "eq.true"}, {"istek": False})
    _instagram_hepsi()
