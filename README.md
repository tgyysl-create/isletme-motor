# İşletme Stüdyo – İş Motoru

GitHub Actions'ta 5 dakikada bir çalışır (Actions → Motor → "Run workflow" ile elle de çalıştırılabilir).

1. Saati gelen **onaylı** öğeleri Instagram'da paylaşır
2. **Reddedilen** öğeleri red notuna göre Claude'a düzelttirir
3. **Sıradaki istekleri** Claude'a planlatır (fotoğraflara bakarak)
4. Görsel/video **üretir** → yönetici uygulamasında *Onay* sekmesine düşer
5. Biten istekleri *Tamamlandı* yapar
6. Bağlı Instagram hesaplarının **istatistiklerini** çeker (hesap 6 saatte, gönderiler 3 saatte,
   hikâyeler saatte bir; uygulamadaki "Şimdi güncelle" beklemeden çalıştırır)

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
