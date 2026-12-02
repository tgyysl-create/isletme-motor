# İşletme Stüdyo – İş Motoru

GitHub Actions'ta çalışır. Supabase tetikler: yeni istek, müşteri fotoğraf yüklemesi, red/onay
anında; ayrıca 5 dakikada bir (yalnızca bekleyen iş varsa). Saatlik GitHub zamanlaması yedektir.
Elle: Actions → Motor → "Run workflow". Kurulum SQL'i: `supabase/tetikleyiciler.sql` (yönetici deposunda).

1. Saati gelen **onaylı** öğeleri Instagram'da paylaşır
2. **Reddedilen** öğeleri red notuna göre Claude'a düzelttirir
3. **Müşterinin yeni yüklediği** fotoğraflardan kendiliğinden istek açar (manuel mod)
4. **Sıradaki istekleri** Claude'a planlatır (fotoğraflara bakarak)
5. Görsel/video **üretir** → yönetici uygulamasında *Onay* sekmesine düşer
6. Biten istekleri *Tamamlandı* yapar

## Reels kurgusu (`motor/kurgu.py`)
Reels, işlenmiş (mankene giydirilmiş/iyileştirilmiş) fotoğraflardan reklam tarzında kurgulanır.
6 stil var: zarif, dinamik, sinematik, moda, vitrin, ritim. Her videoda stil, sahne sırası,
geçişler, kamera hareketleri ve yazı düzeni rastgele seçilir; aynı işletmenin son videolarındaki
stiller tekrarlanmaz. Yönetici uygulamasındaki "Farklı kurgu" butonu aynı fotoğraflarla yeni bir
video çıkarır. Manuel modda yönetici ChatGPT'de hazırladığı fotoğrafları yükleyip videoyu motora yaptırabilir.

`muzik/` klasörüne telifsiz müzik (mp3/m4a/wav) koyarsan her videoya rastgele biri eklenir.

## Gizli değişkenler (Settings → Secrets and variables → Actions → Secrets)
| Ad | Zorunlu | Açıklama |
|---|---|---|
| `SUPABASE_SECRET_KEY` | ✔ | Supabase `sb_secret_...` |
| `ANTHROPIC_API_KEY` | ✔ | Claude API |
| `OPENAI_API_KEY` | – | Varsa "düzenle" modundaki görseller AI ile iyileştirilir |
| `KLING_ACCESS_KEY` / `KLING_SECRET_KEY` | – | Varsa reels parçaları Kling ile videoya çevrilir; yoksa yakınlaşma efekti |

## İsteğe bağlı ayarlar (aynı sayfada → Variables)
`CLAUDE_MODEL` (varsayılan claude-sonnet-5-5), `OPENAI_IMAGE_MODEL` (gpt-image-1),
`KLING_MODEL` (kling-v2-1), `KLING_MODE` (std/pro), `IG_API_VERSION` (v25.0)

Instagram bağlantısı her işletme için yönetici uygulamasındaki işletme ayarlarından girilir.
