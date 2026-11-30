"""Dış yapay zekâ servisleri: Claude (planlama), OpenAI (görsel düzenleme), Kling (video)."""
import base64
import os
import time

import jwt
import requests

ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "").strip() or "claude-sonnet-5-5"

OPENAI_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_IMAGE_MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "").strip() or "gpt-image-1"

KLING_AK = os.environ.get("KLING_ACCESS_KEY", "").strip()
KLING_SK = os.environ.get("KLING_SECRET_KEY", "").strip()
KLING_BASE = (os.environ.get("KLING_API_BASE", "").strip() or "https://api-singapore.klingai.com").rstrip("/")
KLING_MODEL = os.environ.get("KLING_MODEL", "").strip() or "kling-v2-1"
KLING_MODE = os.environ.get("KLING_MODE", "").strip() or "std"


def openai_var():
    return bool(OPENAI_KEY)


def kling_var():
    return bool(KLING_AK and KLING_SK)


# ---------------------------------------------------------------- Claude
def claude_arac(sistem: str, icerik: list, arac: dict, max_tokens=16000) -> dict:
    """Claude'u tek bir aracı (tool) çağırmaya zorlar ve aracın girdisini döndürür.
    Böylece çıktı her zaman geçerli JSON olur."""
    if not ANTHROPIC_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY tanımlı değil")
    govde = {
        "model": CLAUDE_MODEL,
        "max_tokens": max_tokens,
        "system": sistem,
        "tools": [arac],
        "tool_choice": {"type": "tool", "name": arac["name"]},
        "messages": [{"role": "user", "content": icerik}],
    }
    son_hata = None
    for deneme in range(4):
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            json=govde,
            headers={
                "x-api-key": ANTHROPIC_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            timeout=600,
        )
        if r.status_code in (429, 500, 502, 503, 529):
            son_hata = f"Claude {r.status_code}: {r.text[:300]}"
            time.sleep(15 * (deneme + 1))
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"Claude {r.status_code}: {r.text[:500]}")
        for blok in r.json().get("content", []):
            if blok.get("type") == "tool_use":
                return blok["input"]
        raise RuntimeError("Claude araç çıktısı döndürmedi")
    raise RuntimeError(son_hata or "Claude yanıt vermedi")


def resim_blogu(jpeg_veri: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.b64encode(jpeg_veri).decode(),
        },
    }


# ---------------------------------------------------------------- OpenAI
def openai_duzenle(png_veri: bytes, prompt: str, dikey: bool) -> bytes:
    """Ürünü koruyarak görseli iyileştirir. PNG/JPEG bayt döndürür."""
    tam_prompt = (
        "Keep the product exactly the same: same shape, color, fabric, pattern, "
        "buttons and every detail. Do not add any text, letters or logos. "
        + (prompt or "Improve lighting and make it look like a professional product photo.")
    )
    r = requests.post(
        "https://api.openai.com/v1/images/edits",
        headers={"Authorization": f"Bearer {OPENAI_KEY}"},
        data={
            "model": OPENAI_IMAGE_MODEL,
            "prompt": tam_prompt,
            "size": "1024x1536" if dikey else "1024x1536",
            "quality": "high",
            "n": "1",
        },
        files={"image": ("kaynak.png", png_veri, "image/png")},
        timeout=600,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"OpenAI {r.status_code}: {r.text[:400]}")
    veri = r.json()["data"][0]
    if veri.get("b64_json"):
        return base64.b64decode(veri["b64_json"])
    return requests.get(veri["url"], timeout=120).content


# ---------------------------------------------------------------- Kling
def _kling_token():
    simdi = int(time.time())
    return jwt.encode(
        {"iss": KLING_AK, "exp": simdi + 1800, "nbf": simdi - 5},
        KLING_SK,
        algorithm="HS256",
        headers={"alg": "HS256", "typ": "JWT"},
    )


def _kling_basliklar():
    return {"Authorization": f"Bearer {_kling_token()}", "Content-Type": "application/json"}


def kling_baslat(jpeg_veri: bytes, prompt: str, sure_sn: float) -> str:
    """Fotoğraftan video görevi başlatır, görev id'sini döndürür."""
    govde = {
        "model_name": KLING_MODEL,
        "mode": KLING_MODE,
        "image": base64.b64encode(jpeg_veri).decode(),
        "prompt": (prompt or "subtle natural camera movement")[:2400],
        "negative_prompt": "text, watermark, distorted product, extra limbs, blurry",
        "duration": "10" if sure_sn > 5 else "5",
    }
    r = requests.post(f"{KLING_BASE}/v1/videos/image2video", json=govde,
                      headers=_kling_basliklar(), timeout=120)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400 or j.get("code", 0) != 0:
        raise RuntimeError(f"Kling {r.status_code}: {r.text[:400]}")
    return j["data"]["task_id"]


def kling_durum(gorev_id: str):
    """('bekliyor'|'tamam'|'hata', video_url|hata_mesajı)"""
    r = requests.get(f"{KLING_BASE}/v1/videos/image2video/{gorev_id}",
                     headers=_kling_basliklar(), timeout=60)
    j = r.json()
    if r.status_code >= 400 or j.get("code", 0) != 0:
        return "hata", f"Kling {r.status_code}: {r.text[:300]}"
    d = j["data"]
    durum = d.get("task_status")
    if durum == "succeed":
        return "tamam", d["task_result"]["videos"][0]["url"]
    if durum == "failed":
        return "hata", d.get("task_status_msg") or "Kling görevi başarısız"
    return "bekliyor", None
