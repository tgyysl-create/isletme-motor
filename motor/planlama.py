"""İsteği Claude'a planlatır ve plan öğelerini oluşturur. Reddedilen öğeleri revize eder."""
import json
from datetime import datetime, timedelta, timezone

from . import ai, db, gorsel
from .gunluk import log

TR = timezone(timedelta(hours=3))
MAKS_RESIM = 20

TURLER = ["gonderi", "karusel", "hikaye", "reels"]

_OGE_SEMASI = {
    "type": "object",
    "properties": {
        "tur": {"type": "string", "enum": TURLER},
        "planlanan_zaman": {
            "type": "string",
            "description": "ISO 8601, Türkiye saati, ör. 2026-12-02T19:00:00+03:00",
        },
        "medyalar": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Kullanılacak medya kısa adları (m1, m2...). Karusel için 2-10 adet.",
        },
        "gorsel_modu": {
            "type": "string",
            "enum": ["orijinal", "duzenle"],
            "description": "orijinal: fotoğraf iyi, sadece ölçüye oturt. duzenle: AI ile ışık/arka plan iyileştir (ürün aynı kalır).",
        },
        "gorsel_prompt": {
            "type": "string",
            "description": "duzenle modunda İngilizce kısa düzenleme talimatı",
        },
        "video_parcalari": {
            "type": "array",
            "description": "Sadece reels için. Her parça bir medyadan üretilir.",
            "items": {
                "type": "object",
                "properties": {
                    "medya": {"type": "string"},
                    "sure_sn": {"type": "number"},
                    "hareket_promptu": {
                        "type": "string",
                        "description": "İngilizce, kısa kamera/hareket tarifi; ürünü değiştirme",
                    },
                },
                "required": ["medya", "sure_sn", "hareket_promptu"],
            },
        },
        "ekran_metni": {
            "type": "string",
            "description": "Görselin üstüne basılacak kısa Türkçe yazı (en fazla 6 kelime). Gerekmiyorsa boş.",
        },
        "aciklama": {"type": "string", "description": "Instagram açıklaması (Türkçe). Hikayede boş olabilir."},
        "chatgpt_prompt": {
            "type": "string",
            "description": "MANUEL modda: ChatGPT uygulamasına yapıştırılacak Türkçe görsel üretim talimatı (ekli ürün fotoğrafı için). Otomatik modda boş.",
        },
        "capcut_prompt": {
            "type": "string",
            "description": "MANUEL modda ve reels için: CapCut'ta videoyu hazırlamak için Türkçe adım adım talimat ve CapCut AI'a yapıştırılacak hareket promptu. Diğer türlerde boş.",
        },
        "hashtagler": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["tur", "planlanan_zaman", "medyalar", "aciklama", "hashtagler"],
}

PLAN_ARACI = {
    "name": "plan_kaydet",
    "description": "Hazırlanan içerik planını kaydeder.",
    "input_schema": {
        "type": "object",
        "properties": {
            "ozet": {"type": "string"},
            "uyarilar": {"type": "array", "items": {"type": "string"}},
            "ogeler": {"type": "array", "items": _OGE_SEMASI},
        },
        "required": ["ogeler"],
    },
}

OGE_ARACI = {
    "name": "oge_kaydet",
    "description": "Düzeltilmiş tek plan öğesini kaydeder.",
    "input_schema": _OGE_SEMASI,
}

SISTEM = """Sen "{ad}" işletmesinin Instagram içerik planlayıcısısın.

FİRMA
- Sektör: {sektor}
- Marka notları: {notlar}
- Tercih edilen paylaşım saatleri: {saatler}
- Saat dilimi: Türkiye (+03:00). Şu an: {simdi}

KURALLAR
1. İstenen tür ve adetlere BİREBİR uy. "Hepsi" denmişse türleri ve adetleri sen belirle
   (zaman aralığına uygun, makul bir karışım).
2. Sadece verilen medya kısa adlarını (m1, m2...) kullan, uydurma.
3. Medya yetmiyorsa aynı fotoğrafı farklı türde tekrar kullanabilirsin (ör. biri gönderi, biri hikaye);
   aynı gün aynı fotoğrafı iki kez kullanma.
4. Gönderi/reels tercih edilen saatlere; hikayeler 09:00-22:00 arasına dağılsın.
   Aksi istenmedikçe günde en fazla 1 gönderi/reels ve 3 hikaye. Zamanlar geçmişte olamaz.
5. Reels: aksi istenmedikçe 3 parça × 4 saniye. Her parça farklı medyadan olsun (yetmiyorsa tekrar).
   hareket_promptu İngilizce ve kısa olsun (ör. "slow push-in, fabric gently moving in breeze").
   Üründe/kıyafette değişiklik isteme.
6. Açıklamalar Türkçe, samimi, en fazla 3 kısa cümle + bir çağrı (ör. "Bilgi için DM").
   Fiyat, indirim, kampanya UYDURMA; sadece istekte veya marka notlarında varsa kullan.
7. Hashtag: 5-10 adet, # ile, yerel + sektörel karışık.
8. Hikayede açıklama görünmez; mesajı ekran_metni'ne yaz (en fazla 6 kelime). Gönderide ekran_metni
   isteğe bağlı; ürün fotoğrafını kapatmamak için çoğu gönderide boş bırak.
9. gorsel_modu: giyim/aksesuar ürünlerinde "duzenle" (kural 12; istek farklı sunum istiyorsa ona göre). Diğer sektörlerde fotoğraf
   zaten temizse "orijinal"; karanlık, dağınık ya da amatörse "duzenle" ve gorsel_prompt yaz.
10. Karusel istenmemişse karusel üretme.
12. MANKEN (varsayılan): Kıyafet ve aksesuar ürünleri boş, askıda ya da düz zeminde tek başına gösterilmez;
    her görsel ürünü gerçekçi bir mankene giydirilmiş olarak gösterir. ÖNCELİK: İstek metni (ve sonra
    marka notları) bu kuraldan üstündür. İstekte "askıda", "manken olmasın", "düz zeminde", "katlanmış",
    "flat lay" gibi bir sunum isteniyorsa o öğelerde istenen sunumu uygula; istek sadece bazı öğeler
    içinse (ör. "hikayeler askıda") yalnızca onlara uygula, diğerleri mankenli kalsın. Mankeni marka notlarına göre seç;
    not yoksa ürünün tarzına göre karar ver (tesettür/uzun elbise/şal → tesettürlü kadın manken,
    erkek giyim → erkek manken, çocuk giyim → çocuk). Aynı istekteki bütün öğelerde AYNI mankeni
    kullan: mankeni bir kez ayrıntılı tarif et (yaş aralığı, yüz/ten, saç ya da şal stili, makyaj) ve
    bu tarifi her öğenin promptuna kelimesi kelimesine aynen koy. Şal/aksesuar rengini ürünle uyumlu seç.
    Poz: ürünün tamamı görünecek şekilde boy çekimi; zarif, doğal, hafif gülümseyen. Sahne: şık butik,
    sıcak ışıklı stüdyo, sade lüks dekor (bitki, vazo, puf gibi), ürünü gölgelemeyen aksesuar (çanta,
    ayakkabı). Her öğede sahneyi/pozu biraz değiştir ki akış tekdüze olmasın.
{manuel_kurallar}"""


def _simdi_tr():
    return datetime.now(TR)


def _zaman_coz(s: str) -> datetime:
    z = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if z.tzinfo is None:
        z = z.replace(tzinfo=TR)
    return z


def _medya_hazirla(medyalar):
    """[(kisa_ad, satir, jpeg|None)] — videolar için resim yok."""
    sonuc = []
    for i, m in enumerate(medyalar, 1):
        kisa = f"m{i}"
        jpeg = None
        if m["tur"] == "foto":
            try:
                jpeg = gorsel.kucult(db.indir("yuklemeler", m["dosya_yolu"]))
            except Exception as e:  # noqa: BLE001
                log(f"  medya indirilemedi {m['id']}: {e}")
                continue
        sonuc.append((kisa, m, jpeg))
    return sonuc


def _icerik(istek_metni, medya_listesi):
    icerik = []
    for kisa, m, jpeg in medya_listesi:
        not_ = f" — müşteri notu: {m['not_metni']}" if m.get("not_metni") else ""
        if jpeg:
            icerik.append({"type": "text", "text": f"{kisa} (fotoğraf){not_}"})
            icerik.append(ai.resim_blogu(jpeg))
        else:
            icerik.append({"type": "text", "text": f"{kisa} (müşterinin videosu, reels parçası olarak kullanılabilir){not_}"})
    icerik.append({"type": "text", "text": istek_metni})
    return icerik


def _istek_metni(istek, dolu):
    turler = istek.get("turler") or {}
    if turler.get("hepsi"):
        tur_metni = "Hepsi (türleri ve adetleri sen belirle)"
    elif turler:
        adlar = {"gonderi": "gönderi", "hikaye": "hikaye", "reels": "reels (video)", "karusel": "karusel"}
        tur_metni = ", ".join(f"{v} {adlar.get(k, k)}" for k, v in turler.items())
    else:
        tur_metni = "Açıklamadaki isteğe göre"

    if istek.get("zaman_modu") == "tek" and istek.get("tek_zaman"):
        tz = _zaman_coz(istek["tek_zaman"]).astimezone(TR)
        zaman_metni = f"TEK ZAMAN: tüm öğeler tam olarak {tz.isoformat()} zamanında paylaşılacak."
    else:
        zaman_metni = f"TARİH ARALIĞI: {istek['baslangic']} ile {istek['bitis']} arası (iki gün dahil)."

    dolu_metni = ", ".join(dolu) if dolu else "yok"
    return (
        "İSTEK\n"
        f"- İçerik: {tur_metni}\n"
        f"- {zaman_metni}\n"
        f"- Ek açıklama: {istek.get('metin') or '-'}\n"
        f"- Bu işletmede zaten planlı zamanlar (çakıştırma): {dolu_metni}\n\n"
        "Planı plan_kaydet aracıyla kaydet."
    )


MANUEL_KURALLAR = """
11. ÜRETİM MODU: MANUEL. Görselleri ve videoları yönetici kendisi ChatGPT ve CapCut uygulamalarında hazırlayacak.
    Her öğe için:
    - chatgpt_prompt: ChatGPT'ye ürün fotoğrafıyla birlikte yapıştırılacak, Türkçe, tek seferde iyi sonuç verecek net talimat.
      Şunları mutlaka yaz: istenen oran (gönderi 4:5 dikey, hikaye/reels 9:16 dikey), sahne/arka plan, ışık,
      kural 12'deki MANKEN tarifi (her öğede aynı), poz, sahne, ışık, aksesuar, "gerçekçi profesyonel moda
      çekimi" ifadesi, ürünün rengi/deseni/düğmeleri/kesimi/boyu AYNEN korunsun cümlesi, görselde yazı istenip
      istenmediği (ekran_metni varsa üst kısımda zarif serif yazıyla tırnak içindeki metin aynen yazılsın),
      marka notlarındaki kurallar. Prompt yüklenen ürün fotoğrafının mankene giydirileceğini açıkça söylesin.
    - capcut_prompt (sadece reels): CapCut'ta yapılacaklar adım adım (hangi fotoğraf/görsel hangi sırada, her parça kaç saniye,
      geçiş türü, ekran yazısı ve süresi, müzik tarzı) + her parça için CapCut AI'a yapıştırılacak kısa hareket promptu.
    Promptlar yöneticinin kopyalayıp doğrudan kullanacağı netlikte olsun; açıklama yapma, sadece talimat yaz."""


def _sistem(firma, manuel=False):
    saatler = firma.get("paylasim_saatleri") or ["12:30", "19:00"]
    return SISTEM.format(
        manuel_kurallar=MANUEL_KURALLAR if manuel else "",
        ad=firma["ad"],
        sektor=firma.get("sektor") or "-",
        notlar=firma.get("marka_notlari") or "-",
        saatler=", ".join(saatler),
        simdi=_simdi_tr().strftime("%Y-%m-%d %H:%M"),
    )


def _dogrula(ogeler, kisa_map, istek):
    manuel = istek.get("mod") == "manuel"
    """Hataları liste olarak döndürür (boşsa geçerli)."""
    hatalar = []
    simdi = _simdi_tr() - timedelta(minutes=5)
    for i, o in enumerate(ogeler, 1):
        if o.get("tur") not in TURLER:
            hatalar.append(f"öğe {i}: geçersiz tür")
        try:
            z = _zaman_coz(o["planlanan_zaman"])
            if z < simdi and istek.get("zaman_modu") != "tek":
                hatalar.append(f"öğe {i}: zaman geçmişte ({o['planlanan_zaman']})")
        except Exception:  # noqa: BLE001
            hatalar.append(f"öğe {i}: zaman okunamadı")
        kullanilan = list(o.get("medyalar") or [])
        for p in o.get("video_parcalari") or []:
            kullanilan.append(p.get("medya"))
        for k in kullanilan:
            if k not in kisa_map:
                hatalar.append(f"öğe {i}: bilinmeyen medya {k}")
        if manuel:
            if not (o.get("chatgpt_prompt") or "").strip() and o.get("tur") != "reels":
                hatalar.append(f"öğe {i}: chatgpt_prompt yazılmamış")
            if o.get("tur") == "reels" and not (o.get("capcut_prompt") or "").strip():
                hatalar.append(f"öğe {i}: capcut_prompt yazılmamış")
        else:
            if o.get("tur") == "reels" and not o.get("video_parcalari"):
                hatalar.append(f"öğe {i}: reels için video_parcalari yok")
            if o.get("tur") != "reels" and not o.get("medyalar"):
                hatalar.append(f"öğe {i}: medya seçilmemiş")

    turler = istek.get("turler") or {}
    if turler and not turler.get("hepsi"):
        for t, adet in turler.items():
            gercek = sum(1 for o in ogeler if o.get("tur") == t)
            if gercek != int(adet):
                hatalar.append(f"{t}: {adet} istendi, {gercek} planlandı")
    return hatalar


def _oge_satiri(o, kisa_map, firma_id, istek_id, sira, tek_zaman, manuel=False):
    medya_idleri = [kisa_map[k]["id"] for k in (o.get("medyalar") or []) if k in kisa_map]
    parcalar = []
    for p in o.get("video_parcalari") or []:
        if p.get("medya") in kisa_map:
            parcalar.append({
                "medya_id": kisa_map[p["medya"]]["id"],
                "sure_sn": max(2.0, min(float(p.get("sure_sn") or 4), 10.0)),
                "hareket_promptu": p.get("hareket_promptu") or "",
            })
            if kisa_map[p["medya"]]["id"] not in medya_idleri:
                medya_idleri.append(kisa_map[p["medya"]]["id"])
    zaman = tek_zaman or _zaman_coz(o["planlanan_zaman"])
    etiketler = [h if h.startswith("#") else f"#{h}" for h in (o.get("hashtagler") or []) if h.strip()]
    return {
        "firma_id": firma_id,
        "istek_id": istek_id,
        "sira": sira,
        "tur": o["tur"],
        "durum": "manuel_bekliyor" if manuel else "uretiliyor",
        "planlanan_zaman": zaman.astimezone(timezone.utc).isoformat(),
        "kaynak_medya": medya_idleri,
        "uretim": {
            "gorsel_modu": o.get("gorsel_modu") or "orijinal",
            "gorsel_prompt": o.get("gorsel_prompt") or "",
            "video_parcalari": parcalar,
            "mod": "manuel" if manuel else "otomatik",
            "chatgpt_prompt": (o.get("chatgpt_prompt") or "").strip(),
            "capcut_prompt": (o.get("capcut_prompt") or "").strip(),
        },
        "ekran_metni": (o.get("ekran_metni") or "").strip() or None,
        "aciklama": (o.get("aciklama") or "").strip(),
        "hashtagler": etiketler,
        "cikti_yollari": [],
        "hata": None,
    }


def istek_isle(istek):
    firma = db.sec("firmalar", id=f"eq.{istek['firma_id']}")[0]

    secili = istek.get("secili_medya") or []
    if secili:
        medyalar = db.sec("medya", id=f"in.({','.join(secili)})", order="olusturma.asc")
    else:
        medyalar = db.sec("medya", firma_id=f"eq.{firma['id']}", kullanim_sayisi="eq.0",
                          order="olusturma.desc", limit=str(MAKS_RESIM))
        if not medyalar:
            medyalar = db.sec("medya", firma_id=f"eq.{firma['id']}",
                              order="olusturma.desc", limit=str(MAKS_RESIM))
    medyalar = medyalar[:MAKS_RESIM]
    manuel = istek.get("mod") == "manuel"
    if not medyalar and not manuel:
        raise RuntimeError("Bu işletmede kullanılacak fotoğraf yok. Önce fotoğraf yükleyin.")

    medya_listesi = _medya_hazirla(medyalar)
    if medyalar and not medya_listesi:
        raise RuntimeError("Fotoğraflar indirilemedi")
    kisa_map = {k: m for k, m, _ in medya_listesi}

    gelecek = db.sec(
        "plan_ogeleri",
        select="planlanan_zaman,tur",
        firma_id=f"eq.{firma['id']}",
        durum="in.(uretiliyor,onay_bekliyor,onaylandi)",
        planlanan_zaman=f"gte.{datetime.now(timezone.utc).isoformat()}",
    )
    dolu = [f"{_zaman_coz(g['planlanan_zaman']).astimezone(TR):%d.%m %H:%M} ({g['tur']})" for g in gelecek][:40]

    sistem = _sistem(firma, manuel)
    icerik = _icerik(_istek_metni(istek, dolu), medya_listesi)

    plan = ai.claude_arac(sistem, icerik, PLAN_ARACI)
    hatalar = _dogrula(plan.get("ogeler") or [], kisa_map, istek)
    if hatalar:
        log(f"  plan hatalı, düzeltme isteniyor: {hatalar}")
        icerik2 = icerik + [{"type": "text", "text":
                             "Önceki planında şu hatalar vardı, düzeltip tamamını tekrar kaydet:\n- "
                             + "\n- ".join(hatalar)}]
        plan = ai.claude_arac(sistem, icerik2, PLAN_ARACI)
        hatalar = _dogrula(plan.get("ogeler") or [], kisa_map, istek)
        if hatalar:
            log(f"  plan hâlâ uyarılı, yine de kaydediliyor: {hatalar}")

    tek_zaman = None
    if istek.get("zaman_modu") == "tek" and istek.get("tek_zaman"):
        tek_zaman = _zaman_coz(istek["tek_zaman"])

    satirlar = [
        _oge_satiri(o, kisa_map, firma["id"], istek["id"], i, tek_zaman, manuel)
        for i, o in enumerate(plan.get("ogeler") or [], 1)
        if o.get("tur") in TURLER
    ]
    if not satirlar:
        raise RuntimeError("Claude boş plan döndürdü")
    db.ekle("plan_ogeleri", satirlar)

    kullanilan = {mid for s in satirlar for mid in s["kaynak_medya"]}
    for m in medyalar:
        if m["id"] in kullanilan:
            db.guncelle("medya", {"id": f"eq.{m['id']}"},
                        {"kullanim_sayisi": (m.get("kullanim_sayisi") or 0) + 1})

    db.guncelle("istekler", {"id": f"eq.{istek['id']}"}, {
        "durum": "uretiliyor",
        "claude_cikti": plan,
        "hata": ("; ".join(hatalar) if hatalar else None),
    })
    log(f"  {len(satirlar)} öğe planlandı")


def revize_et(oge):
    """Reddedilen öğeyi red notuna göre Claude'a düzelttirir."""
    firma = db.sec("firmalar", id=f"eq.{oge['firma_id']}")[0]
    ids = list(oge.get("kaynak_medya") or [])
    medyalar = db.sec("medya", id=f"in.({','.join(ids)})") if ids else []
    # Seçenek olsun diye işletmenin birkaç fotoğrafını daha ekle
    ek = db.sec("medya", firma_id=f"eq.{firma['id']}", order="olusturma.desc", limit="8")
    for m in ek:
        if m["id"] not in ids:
            medyalar.append(m)
    medya_listesi = _medya_hazirla(medyalar[:12])
    kisa_map = {k: m for k, m, _ in medya_listesi}
    id_kisa = {m["id"]: k for k, m, _ in medya_listesi}

    uretim = oge.get("uretim") or {}
    mevcut = {
        "tur": oge["tur"],
        "planlanan_zaman": _zaman_coz(oge["planlanan_zaman"]).astimezone(TR).isoformat(),
        "medyalar": [id_kisa[i] for i in ids if i in id_kisa],
        "gorsel_modu": uretim.get("gorsel_modu"),
        "gorsel_prompt": uretim.get("gorsel_prompt"),
        "video_parcalari": [
            {"medya": id_kisa.get(p["medya_id"]), "sure_sn": p.get("sure_sn"),
             "hareket_promptu": p.get("hareket_promptu")}
            for p in uretim.get("video_parcalari") or [] if p.get("medya_id") in id_kisa
        ],
        "ekran_metni": oge.get("ekran_metni") or "",
        "aciklama": oge.get("aciklama") or "",
        "hashtagler": oge.get("hashtagler") or [],
        "chatgpt_prompt": uretim.get("chatgpt_prompt") or "",
        "capcut_prompt": uretim.get("capcut_prompt") or "",
    }
    metin = (
        "Aşağıdaki plan öğesi yönetici tarafından REDDEDİLDİ.\n\n"
        f"ÖĞE:\n{json.dumps(mevcut, ensure_ascii=False, indent=1)}\n\n"
        f"YÖNETİCİ NOTU: {oge.get('red_notu') or '(not yok, daha iyi bir versiyon üret)'}\n\n"
        "Nota göre SADECE gerekeni değiştir. Notta söylenmedikçe türü ve zamanı koru. "
        "Düzeltilmiş öğeyi oge_kaydet aracıyla kaydet."
    )
    manuel = (oge.get("uretim") or {}).get("mod") == "manuel"
    yeni = ai.claude_arac(_sistem(firma, manuel), _icerik(metin, medya_listesi), OGE_ARACI, max_tokens=4000)
    if yeni.get("tur") not in TURLER:
        yeni["tur"] = oge["tur"]
    if not yeni.get("planlanan_zaman"):
        yeni["planlanan_zaman"] = mevcut["planlanan_zaman"]
    satir = _oge_satiri(yeni, kisa_map, oge["firma_id"], oge.get("istek_id"), oge.get("sira"), None, manuel)
    for k in ("firma_id", "istek_id", "sira"):
        satir.pop(k, None)
    db.guncelle("plan_ogeleri", {"id": f"eq.{oge['id']}"}, satir)
    log("  öğe revize edildi")
