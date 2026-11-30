"""Supabase REST ve Storage için küçük yardımcılar (secret key ile, RLS'ye takılmaz)."""
import os
import urllib.parse

import requests

URL = os.environ.get("SUPABASE_URL", "https://oajewkkrhwoosjbrfgkj.supabase.co").rstrip("/")
KEY = os.environ["SUPABASE_SECRET_KEY"]

_oturum = requests.Session()


def _basliklar(ek=None):
    h = {"apikey": KEY}
    # Eski tip (JWT) service_role anahtarı ise Authorization da gerekir
    if KEY.startswith("eyJ"):
        h["Authorization"] = f"Bearer {KEY}"
    if ek:
        h.update(ek)
    return h


def _kontrol(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:500]}")
    return r


def sec(tablo, **filtre):
    """sec('istekler', durum='eq.bekliyor', order='olusturma.asc')"""
    params = {"select": "*"}
    params.update(filtre)
    r = _oturum.get(f"{URL}/rest/v1/{tablo}", params=params, headers=_basliklar(), timeout=60)
    return _kontrol(r).json()


def ekle(tablo, veri):
    r = _oturum.post(
        f"{URL}/rest/v1/{tablo}",
        json=veri,
        headers=_basliklar({"Content-Type": "application/json", "Prefer": "return=representation"}),
        timeout=60,
    )
    return _kontrol(r).json()


def guncelle(tablo, filtre: dict, veri):
    """Filtreye uyan satırları günceller, güncellenen satırları döndürür.
    Durum filtresiyle kullanınca 'sahiplenme' sağlar: iki çalışma aynı işi alamaz."""
    r = _oturum.patch(
        f"{URL}/rest/v1/{tablo}",
        params=filtre,
        json=veri,
        headers=_basliklar({"Content-Type": "application/json", "Prefer": "return=representation"}),
        timeout=60,
    )
    return _kontrol(r).json()


def upsert(tablo, veri):
    r = _oturum.post(
        f"{URL}/rest/v1/{tablo}",
        json=veri,
        headers=_basliklar({
            "Content-Type": "application/json",
            "Prefer": "return=representation,resolution=merge-duplicates",
        }),
        timeout=60,
    )
    return _kontrol(r).json()


def indir(kova, yol) -> bytes:
    r = _oturum.get(
        f"{URL}/storage/v1/object/{kova}/{urllib.parse.quote(yol)}",
        headers=_basliklar(),
        timeout=300,
    )
    return _kontrol(r).content


def yukle(kova, yol, veri: bytes, icerik_turu: str):
    r = _oturum.post(
        f"{URL}/storage/v1/object/{kova}/{urllib.parse.quote(yol)}",
        data=veri,
        headers=_basliklar({"Content-Type": icerik_turu, "x-upsert": "true"}),
        timeout=600,
    )
    _kontrol(r)
    return yol


def genel_url(yol):
    return f"{URL}/storage/v1/object/public/ciktilar/{urllib.parse.quote(yol)}"
