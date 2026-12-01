# İstanbul Deprem Yardım Rota Analizi — Kadıköy

**Olası bir İstanbul depreminde itfaiye ve sağlık ekiplerinin Kadıköy'deki toplanma alanlarına ve mahallelere ne kadar sürede, ne kadar güvenilir şekilde ulaşabileceğini gerçek açık verilerle modelleyen bir erişilebilirlik, kapasite ve dağıtım analizi projesi.**

> 🇬🇧 *A post-earthquake accessibility, capacity and dispatch model for Kadıköy (Istanbul): real OSM road network, İBB earthquake-scenario damage estimates, official assembly areas and emergency facilities, per-street closure probabilities, Monte Carlo and event-based simulation, tsunami scenarios, a sourced parameter table with sensitivity analysis. See [English summary](#-english-summary).*

**📦 GitHub:** [github.com/kantoglubora-design/Kadik-y_deprem_yardim_rotasi](https://github.com/kantoglubora-design/Kadik-y_deprem_yardim_rotasi)

```bash
git clone https://github.com/kantoglubora-design/Kadik-y_deprem_yardim_rotasi.git
```

![Karar destek paneli — genel bakış](docs/img/dashboard_genel_bakis.png)

---

## 🎯 Problem

Deprem sonrası "en kısa yol" her zaman "kullanılabilir yol" değildir: dar sokaklar yıkılan binaların enkazıyla, köprü ve viyadükler yapısal hasarla kapanabilir. Yollar açık olsa bile ekip sayısı yüzlerce eşzamanlı olaya yetmeyebilir. Bu proje şu soruları yanıtlar:

- Hangi yol parçasının depremde kapanma olasılığı ne kadar?
- Her resmi toplanma alanına itfaiye **kötü durumda** kaç dakikada ulaşır? Hiç ulaşılamama ihtimali var mı?
- İstasyonların kapasitesi kurtarma gereken binalara yetiyor mu? Hangi dağıtım kuralı ve takviye daha çok binaya ilk 72 saatte ulaşır?
- Tsunami ve deniz yoluyla takviye bu tabloyu nasıl değiştirir?
- Sonuçlar hangi varsayımlara ne kadar duyarlı, simülasyon sayısı yeterli mi?

## 🧩 Yöntem

| Adım | Script | Ne yapar |
|---|---|---|
| 0 | `src/00_veri_indir.py` | İBB deprem senaryosu, OSM ilçe/mahalle sınırları, Kadıköy yol ağı (ilçe + 4.5 km) ve OSM tesislerini indirir |
| 0b | `src/00b_tesis_ve_toplanma_hazirla.py` | İBB itfaiye/sağlık/acil yol/yeşil alan verisini indirir; Kaymakamlık toplanma alanı listesini konumlandırır |
| 1 | `src/01_mahalle_risk_skorlama.py` | Tüm İstanbul için mahalle risk skoru (İstanbul geneli sıralama) |
| 3 | `src/03_kadikoy_rota_analizi.py` | Yol kapanma olasılıkları, Monte Carlo erişilebilirlik (1.000 senaryo), örnek rotalar, harita |
| 4 | `src/04_kadikoy_kapasite_analizi.py` | İtfaiye istasyonu talep/kapasite analizi (statik) |
| 5 | `src/05_kadikoy_dagitim_simulasyonu.py` | Olay bazlı itfaiye dağıtım simülasyonu (politika × kapasite) |
| 6 | `src/06_tsunami_taskin.py` | Tsunami su basma alanı (İBB'ye kalibre), tesis/yol/iskele/bina maruziyeti |
| 7 | `src/07_tsunami_karsilastirma.py` | Tsunami yok / PIN / LSBC / LSY karşılaştırması ve harita |
| 8 | `src/08_duyarlilik_analizi.py` | Her parametre için düşük/yüksek değerle duyarlılık analizi (tornado) |
| 9 | `src/09_monte_carlo_yakinsama.py` | Monte Carlo yakınsaması: N = 300 / 500 / 1.000 / 2.000 / 5.000 |
| 10 | `src/10_model_dogrulama.py` | Model doğrulaması: stres testleri, kapanma senaryoları, gerçek olaylarla örüntü kontrolü |

`03` ve `05` scriptleri `--tsunami PIN|LSBC|LSY` seçeneğiyle tsunami senaryosunda da çalışır (çıktılara `_tsunami_X` eki gelir).

**Mahalle risk skoru** — İBB senaryo verisi, bina stoku (UAVT koduyla) ve OSM mahalle poligonlarıyla birleştirilir. Üç bileşen İstanbul geneli yüzdelik sıraya çevrilir:
`risk = 0.45 × ağır hasarlı bina oranı + 0.35 × (can kaybı + ağır yaralı)/km² + 0.20 × boru hasarı/km²`

**Yol kapanma olasılığı** (her yol parçası için):
- *Enkaz*: mahallenin bina yıkılma oranı × yol sınıfına göre "enkaz yolu kapatır" olasılığı × yol boyunca bina sayısı. Bina sayısı veriden: Kadıköy'de 25.210 bina / 456 km araç yolu → yol boyunca bina başına ~34 m cephe.
- *Yapı*: köprü/viyadük %5, tünel %2
- *Zemin*: İBB boru hasarı yoğunluğu (dolaylı gösterge)
- İBB **1. derece acil ulaşım yolu** ise ×0.5 (park yasağı, öncelikli temizleme)

**Monte Carlo erişilebilirlik (1.000 senaryo)** — her senaryoda her yol kendi olasılığıyla kapanır; tüm itfaiyelerden her noktaya ve her noktadan en yakın hastaneye süre hesaplanır. Toplanma alanı, 100 m içindeki herhangi bir yol noktasına araç ulaşabiliyorsa erişilebilir sayılır (ekip son metreleri yürüyebilir). Senaryo sayısı yakınsama analizine göre seçildi (aşağıda).

**Gerçekçi rota simülasyonu** — ekip planlanan rotayı izler; kapalı yola geldiğinde 60 sn kaybeder ve oradan açık yollarla devam eder. "En hızlı" ve "en güvenilir" (`süre + λ·(−ln(1−p))`) rotalar bu şekilde karşılaştırılır.

**İstasyon talep/kapasite (statik)** — her mahalle normal koşulda en yakın istasyona atanır (sorumluluk bölgesi). Talep = %90 × çok ağır hasarlı + %25 × ağır hasarlı bina. İBB istasyon başına kaynak yayımlamadığı için İstanbul toplamları (araç, personel, grup/müfreze sayısı) "grup amirliği = 2 × müfreze" varsayımıyla dağıtılır. Ekip sayısı hem araçla hem nöbetteki personelle (24/48 düzeni → 3 vardiya, 5 kişilik ekip) sınırlanır. Bina başına 6 saat çalışma ve günde 18 saat fiilî çalışma ile "her binaya bir kez ulaşma" süresi hesaplanır.

**Dağıtım simülasyonu (olay bazlı)** — her tekrarda:
- yollar rastgele kapanır;
- kurtarma gereken binalar mahalle bazında üretilir (çok ağır ~ Poisson, %90'ı kurtarma ister; ağır ~ Binom, %25'i);
- çalışma süresi log-normaldir (ort. 6 saat; günde 18 saat çalışıldığı için takvim süresi ×24/18).

Ekipler istasyonlarından çıkar, boşaldıkça dağıtım politikasına göre sıradaki binaya gider; kapalı yolları araçla değil enkaz üzerinden yaya (1 m/s) geçer. İki politika ("en yakın önce", "en ağır hasarlı önce") ve dört kapasite senaryosu aynı rastgele çekimlerle karşılaştırılır:
- nöbetçi vardiya;
- + 6. saatte izinli personel;
- + 24. saatte 10 dış ekip **karayoluyla** istasyonlara;
- + aynı 10 ekip aynı saatte **denizden** Kadıköy ve Bostancı iskelelerine.

Deniz senaryosunda her iskele %30 olasılıkla kullanılamaz; kapalı iskelenin ekipleri diğerine, iki iskele de kapalıysa karayoluna yönlenir.

**Tsunami** — İBB–ODTÜ Kadıköy tsunami raporunun (2020) mahalle tabloları için üç senaryo kullanılır: PIN (Prens Adaları Fayı, sismik), LSBC ve LSY (denizaltı heyelanları). Taşkın haritaları raporda yalnızca resim olduğu için su basma alanı yaklaşık olarak üretilir:
1. Copernicus 30 m yükseklik modeli üzerinde her kara pikselinin denizden ulaşılabileceği en düşük su seviyesi hesaplanır.
2. Her mahalle için su seviyesi, taşkın alanı İBB'nin verdiği alana eşit olacak şekilde seçilir.
3. Derinlikler, mahallenin İBB ortalama derinliğine ölçeklenir.

Taşkındaki yollara derinliğe bağlı bir kapanma olasılığı eklenir (log-normal, medyan 1 m; yöntem [Williams vd. 2020](https://nhess.copernicus.org/articles/20/451/2020/)). İskelelerin kullanılamama olasılığı derinliğe göre artar (medyan 2 m) ve depremden kaynaklanan %30'luk payla birleştirilir.

**Tsunami bina hasarı** — İBB'nin mahalle bazında "suyla temas eden bina" sayıları (PIN 751, LSBC 1.222, LSY 1.374) kullanılır:
- Her binaya, mahallenin taşkın derinliği dağılımından bir derinlik atanır.
- Log-normal kırılganlık eğrileriyle bu derinlikten **yıkılma** (kurtarma önceliği 1) ve **ağır hasar** (öncelik 2) olasılıkları hesaplanır.
- Depremde zaten ağır hasar görmüş binalar düşülür (çift sayım olmaz).
- Bu binalar dağıtım simülasyonuna taşkın alanındaki ek kurtarma olayları olarak girer.

Eğrilerin biçimi literatürle uyumlu: betonarme ve 2 kattan yüksek binalar belirgin şekilde daha dayanıklı ([Suppasri vd. 2013](https://doi.org/10.1007/s11069-012-0487-8)). Kadıköy binalarının %63'ü 5 kat ve üstü. Sayısal değerler kaynaktan doğrulanamadığı için **varsayım** ve üç düzeyde çalıştırılıyor (medyan derinlik yıkılma / ağır hasar: düşük 9 / 4 m, orta 6 / 2.5 m, yüksek 4 / 1.5 m).

## 🔧 Parametreler ve kaynakları

Tüm fiziksel ve davranışsal parametreler tek bir tabloda: [`data/parametreler.csv`](data/parametreler.csv). Her parametre için:
- **kaynak türü**: `veri` / `literatur` / `literatur_yontem` (yöntem literatürden, değer varsayım) / `varsayim`
- kaynak bağlantısı ve gerekçe
- **düşük / orta / yüksek** değer ve hangi yönün kötümser olduğu

Scriptler değerleri `P("AD")` ile okur (`src/parametreler.py`); varsayılan "orta". Kod değiştirmeden bir parametreyi değiştirmek için:

```powershell
$env:DEPREM_DUZEY = "KURTARMA_SAAT=yuksek"; python src/05_kadikoy_dagitim_simulasyonu.py
$env:DEPREM_SENARYO = "kotumser"; python src/05_kadikoy_dagitim_simulasyonu.py
```

| Kaynak türü | Sayı | Örnekler |
|---|---|---|
| Veri | 2 | vardiya düzeni (Belediye İtfaiye Yönetmeliği, 24/48), bina cephe aralığı (İBB bina sayısı / OSM yol uzunluğu) |
| Literatür | 5 | bina başına kurtarma süresi, günlük fiilî çalışma saati, çok ağır hasarlı binalarda mahsur kalma, izinli personel katılımı, dış takviye zamanı |
| Literatür yöntemi, değer varsayım | 5 | enkaz yol kapatma, köprü hasarı, iskele hasarı, tsunami yol kırılganlığı |
| Varsayım | 13 | araç hızı, ekip büyüklüğü, ağır hasarlı binalarda kurtarma payı, takviye ekip sayısı, … |

Öne çıkan kaynaklar:
- **Çalışma saati**: 2023 Türkiye'de 24/7 için tasarlanmış ağır kurtarma ekibi gece durdurmalar nedeniyle fiilen **12–14 saat/gün** çalıştı ([Ürdün ekibi çalışması](https://pmc.ncbi.nlm.nih.gov/articles/PMC12702516/)). Model önceki sürümde ekiplerin kesintisiz çalıştığını varsayıyordu.
- **Kurtarma süresi**: tek bir kurtarma 5–18 saat sürdü (İngiltere ve Kanada ekipleri, 2023). 1999 Marmara'da mahsur kalma süresi ort. 6.7 ± 5.7 saat. Armenia 1988'de canlı kurtarılanların %89'u ilk 24 saatte çıkarıldı; 72 saatten sonra hayatta kalma hızla düşüyor ([Macintyre vd. 2006](https://pubmed.ncbi.nlm.nih.gov/16602260/)).
- **Mahsur kalma**: Coburn–Spence modelinde çöken binada sakinlerin ortalama ~%74'ü mahsur kalır.
- **Bina cephe aralığı**: veriden 34 m. Önceki sürümdeki 12 m varsayımı enkaz kapanmalarını ~3 kat abartıyordu.

## 📊 Veri kaynakları

| Veri | Kaynak |
|---|---|
| Deprem senaryosu (7.5 Mw; bina hasarı, can kaybı, boru hasarı) | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/deprem-senaryosu-analiz-sonuclari) |
| Mahalle bina stoku (2017) | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/mahalle-bazli-bina-analiz-verisi) |
| İtfaiye istasyonları (2025) | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/itfaiye-istasyonlari-konum-bilgileri) |
| Sağlık kurumları | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/istanbul-saglik-kurum-ve-kuruluslari-verisi) |
| 1. derece acil ulaşım yolları (UKOME 2024/2-1) | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/1-derece-acil-ulasim-yollari-verisi) |
| Kentsel açık ve yeşil alanlar | [İBB Açık Veri](https://data.ibb.gov.tr/dataset/kentsel-acik-ve-yesil-alanlar) |
| İtfaiye araç / personel / istasyon sayıları (İstanbul toplamı) | İBB Açık Veri: [araç](https://data.ibb.gov.tr/dataset/itfaiye-arac-sayisi), [personel](https://data.ibb.gov.tr/dataset/itfaiye-personel-sayisi), [istasyon](https://data.ibb.gov.tr/dataset/itfaiye-istasyon-sayisi) |
| Toplanma alanları listesi (18.10.2021, 153 alan) | [Kadıköy Kaymakamlığı](https://kadikoy.gov.tr/afad-toplanma-alanlari) |
| Tsunami su basma tabloları (PIN, LSBC, LSY; mahalle bazında) | [İBB–ODTÜ Kadıköy Tsunami Risk Analizi ve Eylem Planı (2020)](https://depremzemin.ibb.istanbul/uploads/prefix-kadikoy-tsunami-666af1a6622fe.pdf) — elle aktarıldı: `data/raw/ibb/kadikoy_tsunami_mahalle.csv` |
| Yükseklik modeli (30 m) | [Copernicus GLO-30 DEM](https://registry.opendata.aws/copernicus-dem/) (AWS açık veri) |
| Deniz tahliye iskeleleri (Kadıköy, Bostancı) | AFAD İstanbul tahliye planı (basın: [Cumhuriyet, 2025](https://www.cumhuriyet.com.tr/yasam/buyuk-istanbul-depremi-icin-tahliye-plani-aciklandi-23-stratejik-nokta-2332419)); konumlar OSM |
| Yol ağı, mahalle/ilçe sınırları, park/okul/cami vb. | OpenStreetMap (OSMnx, Overpass, Nominatim) |

Toplanma alanı listesinde koordinat yoktur. 97 alan OSM/İBB nesneleriyle isim + mahalle + tip kontrolüyle otomatik, 55 alan elle konumlandırıldı (`data/manual/toplanma_alanlari_elle_konum.xlsx`). Elle girilenlerden 14'ü şüpheli olduğu için **doğrulanmamış** işaretlidir; haritada gösterilir, analize girmez.

## 🗂️ Proje yapısı

```
src/
  00_veri_indir.py                  00b_tesis_ve_toplanma_hazirla.py
  01_mahalle_risk_skorlama.py       03_kadikoy_rota_analizi.py
  04_kadikoy_kapasite_analizi.py    05_kadikoy_dagitim_simulasyonu.py
  06_tsunami_taskin.py              07_tsunami_karsilastirma.py
  08_duyarlilik_analizi.py          09_monte_carlo_yakinsama.py
  10_model_dogrulama.py
  parametreler.py                   # data/parametreler.csv okuyucu
  eski/                             # ilk sürüm (Zeytinburnu) scriptleri
app/dashboard.py                    # Streamlit karar destek paneli
tools/readme_pdf.py                 # README → docs/README.pdf
tools/readme_grafikleri.py          # README sonuç grafikleri → docs/img/sonuc_*.png
tools/dashboard_ekran_goruntusu.py  # panel ekran görüntüleri → docs/img/dashboard_*.png
data/
  parametreler.csv  ← tüm model parametreleri, kaynakları, düşük/orta/yüksek
  raw/        ibb_deprem_senaryosu.csv, ibb/, osm/, dem/, kaymakamlık PDF'i
  manual/     toplanma_alanlari_elle_konum.xlsx   ← elle düzenlenen konum dosyası
  processed/  istanbul_mahalle_risk.*, kadikoy_* çıktıları, tsunami/, duyarlilik/, monte_carlo/
examples/
  kadikoy_deprem_rota_haritasi.html  ★ erişilebilirlik ve rotalar
  kadikoy_kapasite_haritasi.html     ★ istasyon sorumluluk bölgeleri ve kapasite
  kadikoy_dagitim_egrileri.png       ★ zamana göre ulaşılan bina oranı (politika × kapasite)
  kadikoy_dagitim_haritasi.html      ★ mahalle bazında çok ağır hasarlılara ilk ulaşma süresi
  kadikoy_tsunami_haritasi.html      ★ tsunami su basma alanları, kapanan yollar, iskeleler
  duyarlilik_tornado.png             ★ parametre duyarlılığı
  monte_carlo_yakinsama.png          ★ simülasyon sayısına göre kararlılık
  model_dogrulama.png                ★ stres testleri, senaryolar, gerçek olaylarla karşılaştırma
```

## 🚀 Çalıştırma

```bash
pip install -r requirements.txt
python src/00_veri_indir.py                  # ~10-15 dk (Overpass yoğunluğuna bağlı)
python src/00b_tesis_ve_toplanma_hazirla.py
python src/01_mahalle_risk_skorlama.py
python src/03_kadikoy_rota_analizi.py        # 1.000 senaryo, ~2 dk; --senaryo 5000 --tohum 42
python src/04_kadikoy_kapasite_analizi.py
python src/05_kadikoy_dagitim_simulasyonu.py # 100 tekrar, ~10 dk; --tekrar 300 --tohum 7

# Tsunami
python src/06_tsunami_taskin.py
python src/03_kadikoy_rota_analizi.py --tsunami PIN        # LSBC, LSY için tekrarla
python src/05_kadikoy_dagitim_simulasyonu.py --tsunami PIN # yol + iskele + bina hasarı; LSBC, LSY için tekrarla
python src/05_kadikoy_dagitim_simulasyonu.py --tsunami LSY --kirilganlik yuksek   # duyarlılık
python src/05_kadikoy_dagitim_simulasyonu.py --tsunami PIN --tsunami-bina-yok     # yalnızca yol ve iskele
python src/07_tsunami_karsilastirma.py

# Duyarlılık ve Monte Carlo yakınsaması
python src/08_duyarlilik_analizi.py          # ~60 koşu, ~1.5 saat; yarıda kalırsa kaldığı yerden devam eder
python src/09_monte_carlo_yakinsama.py --bolum 03   # 5.000 senaryo, ~1 dk
python src/09_monte_carlo_yakinsama.py --bolum 05   # 5.000 tekrar, ~1-3 saat
python src/10_model_dogrulama.py             # 19 koşu, 6 paralel, ~30-40 dk

# Kapanma modelini değiştirmek (doğrulama senaryoları): yok | model | rastgele | kumelenmis | kritik
$env:DEPREM_KAPANMA_MODELI = "kritik"; python src/03_kadikoy_rota_analizi.py

# README görselleri: sonuç grafikleri ve (panel açıkken) ekran görüntüleri -> docs/img/
python tools/readme_grafikleri.py
python tools/dashboard_ekran_goruntusu.py    # pip install playwright; kurulu Edge'i kullanır

# Yalnızca yol ağını farklı genişlikte yeniden indirmek için:
python src/00_veri_indir.py --sadece-yol --tampon 4500
```

## 🖥️ Karar destek paneli (dashboard)

Teknik bilgisi olmayan kullanıcılar (afet koordinasyon merkezi, belediye, muhtarlık) için Streamlit arayüzü. Ağır hesaplar (Monte Carlo, dağıtım simülasyonu, doğrulama) önceden üretilmiş çıktılardan okunur, bu nedenle panel birkaç saniyede açılır.

```bash
pip install -r requirements.txt
python -m streamlit run app/dashboard.py     # tarayıcıda http://localhost:8501
```

**Sol menü:** deprem senaryosu (İBB Mw 7.5 / + tsunami PIN, LSBC, LSY; tsunami bina hasarı açık/kapalı; LSY'de bina kırılganlığı düşük/orta/yüksek) ve mahalle seçimi. Bütün bölümler seçime göre güncellenir.

| Bölüm | Ne gösterir |
|---|---|
| 🏠 Genel bakış | Seçili mahalle ya da ilçe için temel göstergeler (risk, itfaiye p90 süresi, ulaşılamama olasılığı, 72 saatte ulaşılan çok ağır hasarlı bina oranı) ve sade dilde özet; mahalle sıralama grafiği |
| 🗺️ Harita | Yol kapanma olasılığı (eşik kaydırıcısı), itfaiye istasyonları, hastaneler, toplanma alanları (itfaiye p90 süresine göre renkli), tsunami taşkın alanı; mahalleler seçilen ölçüye göre renklenir |
| 🚒 Rota karşılaştırması | Seçilen toplanma alanına **en kısa** ve **en güvenilir** rota (maliyet = süre + λ·(−ln(1−p)), λ kaydırıcısı). İki rota için süre, uzunluk, riskli parça sayısı, açık kalma olasılığı (hesap + canlı Monte Carlo) ve kapanmalar bilinseydi en iyi süre |
| 📊 Erişilebilirlik | Mahalle ve toplanma alanı bazında itfaiye / hastane medyan ve p90 süreleri, 10 dk içinde ulaşma ve ulaşılamama olasılıkları; CSV indirme |
| 🎲 Monte Carlo | N = 300 … 5.000 için ortalama, %95 güven aralığı, en kötü %5 (CVaR) ve ulaşılamama olasılığı; 5.000 tekrarlık kurtarma dağılımı (en kötü %5 vurgulu) |
| 👷 Ekip dağıtımı | 4 kapasite × 2 öncelik kuralı (ortalama ve %5–%95 aralığı), mahalle bazında ilk ulaşma süreleri ve **"ya olursa?" hesaplayıcısı**: ekip sayısı, bina başı kurtarma süresi, günlük çalışma saati ve kurtarma payları değiştirilerek istasyon bitirme süreleri anında yeniden hesaplanır |
| 📚 Varsayımlar ve doğrulama | Parametre tablosu (kaynak türüne göre filtre), duyarlılık tornado grafiği, doğrulama grafiği, senaryo karşılaştırması ve gerçek depremlerle karşılaştırma |

### Ekran görüntüleri

**Harita** — LSY tsunami senaryosu: yollar kapanma olasılığına göre renkli, mavi alan taşkın bölgesi, yeşil noktalar toplanma alanları, kırmızı işaretler itfaiye istasyonları.

![Harita: yol kapanma olasılığı ve tsunami alanı](docs/img/dashboard_harita_tsunami.png)

**Rota karşılaştırması** — Fikirtepe'de bir toplanma alanı, risk ağırlığı 600 sn: güvenilir rota 0.5 dk daha uzun, tamamen açık kalma olasılığı %52 → %63.

![En kısa ve en güvenilir rota](docs/img/dashboard_rota_karsilastirma.png)

**Ekip dağıtımı** — 4 kapasite × 2 öncelik kuralı ve mahalle bazında ilk ulaşma süreleri.

![Ekip dağıtım senaryoları](docs/img/dashboard_ekip_dagitimi.png)

**"Ya olursa?" hesaplayıcısı** — kaydırıcılarla ekip sayısı, kurtarma süresi ve çalışma saati değiştirilir; istasyon bitirme süreleri anında güncellenir.

![Ya olursa hesaplayıcısı](docs/img/dashboard_ya_olursa.png)

**Monte Carlo** — tekrar sayısına göre %95 güven aralığı ve 5.000 tekrarlık kurtarma dağılımı (kırmızı: en kötü %5).

![Monte Carlo sonuçları](docs/img/dashboard_monte_carlo.png)

Canlı hesaplanan yalnızca iki şey vardır: rota karşılaştırması (scipy Dijkstra, 500 senaryo ~1 sn) ve "ya olursa?" hesaplayıcısı (statik kapasite formülü; yol ve sıra etkisini içermez). Diğer bütün sayılar `src/` betiklerinin çıktısıdır; betikler yeniden çalıştırılınca panel yeni sonuçları otomatik gösterir.

## 🔍 Bulgular

Aşağıdaki sonuçlar parametrelerin **orta** değerleriyle elde edildi (`data/parametreler.csv`). Önceki sürüme göre en büyük değişiklik ekiplerin günde 18 saat çalışması ve veriden alınan bina cephe aralığı. Bu yüzden kapanmalar azaldı, kapasite sonuçları kötüleşti.

![Mahalle özeti: risk, itfaiye erişimi, 72 saatte kurtarma](docs/img/sonuc_mahalle_ozeti.png)

### Yol ağı ve erişilebilirlik (1.000 senaryo)

![Toplanma alanlarına itfaiye erişim süresi](docs/img/sonuc_toplanma_erisim.png)

- **Kadıköy'ün en riskli mahalleleri**: Fikirtepe, Zühtüpaşa, Dumlupınar, Hasanpaşa, Eğitim. İstanbul genelinde ilçe orta sıralarda (mahalleler 959 içinde 191.–554.). Bu sıralama risk ağırlıklarına duyarlı değil (aşağıda).
- Senaryo başına yol parçalarının ortalama **%3.5'i** kapanıyor; kapanma olasılığı %30'u aşan 49 parça var (çoğu Kadıköy merkezinin dar sokakları).
- Sık sokak ağı sayesinde **138 doğrulanmış toplanma alanının tamamına** itfaiye kötü durumda bile 10 dk içinde ulaşabiliyor. Toplanma alanlarına ortalama ulaşım ~4 dk, en kötü %5 senaryoda en kötü alan ~9 dk.
- **23 Nisan Parkı (Zühtüpaşa)** en kırılgan alan: senaryoların %2.2'sinde araçla 100 m içine ulaşılamıyor (iki erişim sokağının ikisi de dar ve yüksek riskli). Örnek rota simülasyonunda (tek hedef noktası) bu oran %11.5.
- **Bostancı ve Kozyatağı** en uzak bölgeler (normal koşulda ~7 dk). Komşu ilçe istasyonları ağa eklendiğinde de değişmedi: bu bölgeye en yakın istasyon hâlâ Erenköy.
- **"En güvenilir rota" Kadıköy'de belirgin bir avantaj sağlamıyor.** En hızlı rotanın baştan sona açık kalma olasılığı %32–61, ama kapalı yolu dolaşmak 1–2 dk sürdüğü için önceden riskten kaçınmak gerçek varış süresini kısaltmıyor. Pratik çıkarım: Kadıköy'de rota seçiminden çok **anlık yol durumu bilgisi** ve **tek erişimli alanların** önceden belirlenmesi önemli.

### Kapasite

- **Asıl darboğaz yol değil, kapasite.** Kadıköy İtfaiyesi (grup amirliği, tahmini 5 ekip) sorumluluk bölgesinde ~219 kurtarma gerektiren binayla karşı karşıya: hepsine bir kez ulaşmak **~347 saat (~14 gün)** sürüyor, ilk 72 saatte yalnızca **%21'ine** ulaşılabiliyor. Erenköy (tahmini 2.5 ekip, 101 bina): ~319 saat, 72 saatte %23.

### Dağıtım simülasyonu (100 tekrar)

![Zamana göre ulaşılan bina oranı: kapasite × öncelik kuralı](examples/kadikoy_dagitim_egrileri.png)

Kadıköy'deki çok ağır hasarlı binaların ilk 72 saatte ilk ekibin ulaştığı payı:

| Kapasite | En yakın önce | En ağır hasarlı önce |
|---|---|---|
| Yalnızca nöbetçi vardiya | %25 | %41 |
| + izinli personel (6. saat) | %47 | **%84** |
| + 10 dış ekip (24. saat) | %66 | %100 |

- **Öncelik kuralı tek başına çok etkili**: çok ağır hasarlılara öncelik vermek, tüm binalardaki toplam ilerlemeyi düşürmeden (%24 → %25) çok ağır hasarlılarda 72 saatlik kapsamayı %25'ten %41'e çıkarıyor.
- **En büyük kaldıraç izinli personelin hızlı çağrılması**: dış yardım olmadan, ikinci vardiyanın 6. saatte katılması ve doğru önceliklendirme ile çok ağır hasarlıların ~%84'üne 72 saatte ulaşılabiliyor.
- **Bedeli**: öncelik kuralı ağır hasarlı (ikinci öncelikli) binaları bekletiyor. Bu binalarda 72 saatlik kapsama "en ağır önce" ile %0 (nöbetçi) / %0 (+ izinli) / %19 (+ dış ekip), "en yakın önce" ile %23 / %47 / %65. Hangi kuralın daha çok can kurtaracağı, ağır hasarlı binalarda kaç kişinin ne kadar süre hayatta kalabildiğine bağlı; model hayatta kalma eğrisi içermediği için bu soruyu yanıtlamıyor.
- **Mekânsal eşitsizlik**: izinli personel + en ağır önce senaryosunda istasyona uzak **Bostancı ve Kozyatağı**'nda çok ağır hasarlı binalara medyan ilk ulaşma **~74–76 saat**, 72 saatte kapsama yalnızca **%34–36**; istasyona yakın Göztepe ve Osmanağa'da ise ~18 saat. Doğu Kadıköy'e önceden ekip konuşlandırmanın değeri belirgin.
- **Deniz yoluyla takviye toplamı değil, dağılımı değiştiriyor.** Aynı 10 ekip aynı saatte karayolu yerine iskelelerden girdiğinde Kadıköy geneli neredeyse aynı kalıyor (çok ağır hasarlılara medyan ilk ulaşma 37 / 36 saat, tüm binalarda 72 saatte %68 / %67). Ama yük doğuya kayıyor:
  - Bostancı **60 → 38 saat**, Kozyatağı 57 → 46, Suadiye 47 → 39;
  - buna karşılık istasyonlara yakın Merdivenköy 29 → 34, Erenköy 22 → 25, Dumlupınar 50 → 54.

  Değeri olan **Bostancı iskelesi**: istasyonların en zayıf kapsadığı bölgeye doğrudan giriş sağlıyor. Kara yolu tıkandığında deniz İstanbul için temel alternatif olarak görülüyor ([Ozkapici vd. 2016](https://link.springer.com/article/10.1007/s11069-016-2318-9)); 2023'te yaralı tahliyesi ve yüzer hastane olarak gemiler kullanıldı. Ancak liman ve iskele arka alanlarındaki zemin oturmaları erişimi kısıtladı ([ASCE saha raporu](https://doi.org/10.1061/AOMJAH.AOENG-0028)).

### Tsunami

![Tsunami senaryolarında 72 saatte ulaşılan çok ağır hasarlı bina oranı](docs/img/sonuc_tsunami_karsilastirma.png)

- **Su basma alanı ve yol ağı**: tsunami yaklaşık 1.6–2.3 km²'yi su altında bırakıyor. Bu alanda 22–34 km yol var; derinlikle ağırlıklandırınca 13–26 km'nin kapanması bekleniyor. Bunun 3–4 km'si 1. derece acil ulaşım yolu.
- **Kıyıda itfaiye erişimi belirgin düşüyor**: ≤10 dk ulaşma olasılığı tsunami yok → PIN → LSY:

  | Mahalle | Tsunami yok | PIN | LSY |
  |---|---|---|---|
  | Fenerbahçe | %100 | %91 | %82 |
  | Zühtüpaşa | %96 | %91 | %76 |
  | Caddebostan | %99 | %89 | %84 |
  | Caferağa | %99 | %99 | %88 |

  İç mahalleler etkilenmiyor.
- **Kadıköy İtfaiye İstasyonu** taşkın sınırına 22–33 m uzaklıkta (Kuşdili / Kurbağalıdere ağzı). İstasyon su almıyor ama çevresindeki yollar taşkında. Taşkın alanında hastane yok. Resmî toplanma alanlarından yalnızca **Kuşdili İspark Otoparkı** açıkça taşkında (0.6–1.7 m); 4 alan daha LSY'de taşkın sınırına 50 m içinde.
- **Deniz takviyesinin avantajı tsunamide büyük ölçüde kayboluyor.** İskelelerin kullanılamama olasılığı tsunami yokken %30. Tsunamide Kadıköy iskelesinde %66–95'e, Bostancı iskelesinde %92–97'ye çıkıyor. Bostancı'nın deniz takviyesinden kazancı 22 saatten 2–3 saate iniyor. Deniz yolunun en çok işe yaradığı kıyı ile tsunaminin vurduğu kıyı aynı yer.
- **Yalnızca yol etkisi dağıtım simülasyonunu değiştirmiyor** (izinli + en ağır önce: çok ağır hasarlılarda 72 saatte %84 → %84). Ekiplerin kapalı yolu yürüyerek geçebildiği saat ölçeğinde gecikme dakikalarla sınırlı.
- **Asıl etki bina hasarından geliyor.** Beklenen tsunami yıkılması orta kırılganlıkta, parantez içinde düşük–yüksek aralığıyla:

  | Senaryo | Beklenen yıkılma |
  |---|---|
  | PIN | 23 (6–67) |
  | LSBC | 74 (22–187) |
  | LSY | 163 (61–333) |

  Karşılaştırma için depremin Kadıköy'deki çok ağır hasarlı bina sayısı 208. Tsunami hasarı, deprem hasarının düşük olduğu kıyıda yoğunlaşıyor: Caddebostan, Fenerbahçe, Suadiye, Bostancı.
- **Çok ağır hasarlı binaların 72 saatte ilk ekibin ulaştığı payı** (en ağır önce, Kadıköy; LSY satırında parantez düşük–yüksek kırılganlık):

  | | İzinli personel (dış yardım yok) | + 10 dış ekip |
  |---|---|---|
  | Tsunami yok | %84 | %100 |
  | PIN | %76 | %98 |
  | LSBC | %62 | %87 |
  | LSY | **%47** (%65 – %33) | %67 (%91 – %46) |
- **Tsunamide yıkılan binalara çok daha geç ulaşılıyor.** LSY'de (orta kırılganlık, izinli personel) ilk 72 saatte ilk ekibin ulaştığı pay depremde yıkılanlarda %75, tsunamide yıkılanlarda yalnızca %13. Tsunami hasarı en düşük kapasiteli istasyonun bölgesine düşüyor: **Erenköy İstasyonu** (~2.5 ekip) depremden ~100 binaya ek olarak tsunamiden ~140 kurtarma gereken bina alıyor.

### Duyarlılık analizi

Her parametre sırayla düşük ve yüksek değerine çekildi (diğerleri orta; 30 tekrar, ortak rastgele sayılar). Ayrıca tüm parametreler birlikte kötümser ve iyimser uca çekildi. Grafik: [`examples/duyarlilik_tornado.png`](examples/duyarlilik_tornado.png), tablo: `data/processed/duyarlilik/duyarlilik_ozet.csv`.

![Duyarlılık analizi (tornado)](examples/duyarlilik_tornado.png)

**Çok ağır hasarlılara 72 saatte ulaşma** (izinli personel + en ağır önce; orta %84; tümü kötümser %17, tümü iyimser %100):

| Parametre | Kaynak türü | Düşük değerde | Yüksek değerde |
|---|---|---|---|
| Bina başına kurtarma süresi (3 / 6 / 12 sa) | literatür | %100 | %43 |
| Günlük fiilî çalışma (12 / 18 / 24 sa) | literatür | %56 | %99 |
| İzinli personel katılımı (×1.5 / ×2 / ×3) | literatür | %62 | %100 |
| Çok ağır hasarlılarda kurtarma payı (%70 / %90 / %100) | literatür | %99 | %74 |
| Ekip büyüklüğü (4 / 5 / 6 kişi) | varsayım | %93 | %70 |
| Yangın araçlarının kurtarma payı (%30 / %50 / %70) | varsayım | %74 | %84 |

- Sonucu **kurtarma süresi, çalışma saati ve izinli personel** belirliyor. Bunlar literatüre dayansa da aralıkları geniş. Belirsizliği en çok azaltacak veri: 2023 depremindeki bina başına ekip-saat ve ekiplerin fiilî çalışma düzeni.
- **Ekip büyüklüğü** saf varsayım ve 6. sırada; İBB İtfaiyesi'nden istasyon başına personel / araç verisi bu belirsizliği kapatır.
- **Yol parametreleri** (enkaz kapatma, köprü, bina cephe aralığı, acil yol) saatlik dağıtım sonucunu neredeyse hiç etkilemiyor (±1 puan).
- **Dakika ölçeğindeki erişilebilirlikte** tek etkili parametre **araç hızı**: toplanma alanlarına kötü durum (p90) süresi düşük hızda 7.2 dk, yüksek hızda 3.2 dk (orta 4.2). Diğer yol parametrelerinin etkisi ±0.2 dk.
- **Risk skoru ağırlıkları**: beş farklı ağırlık setinde (eşit, bina ağırlıklı, insan ağırlıklı, altyapı ağırlıklı) Kadıköy mahalle sıralaması neredeyse aynı (Spearman ≥ 0.94); ilk 5 mahallenin en az 4'ü her sette aynı (Fikirtepe, Zühtüpaşa, Dumlupınar, Hasanpaşa).

### Monte Carlo yakınsaması

Tek bir 5.000'lik zincirden N = 300 / 500 / 1.000 / 2.000 / 5.000 için ilk N senaryo değerlendirildi. Ayrıca 5.000 senaryo N büyüklüğünde ayrık gruplara bölünerek tahminin gerçekte ne kadar oynadığı ölçüldü. Grafik: [`examples/monte_carlo_yakinsama.png`](examples/monte_carlo_yakinsama.png), tablolar: `data/processed/monte_carlo/`.

![Monte Carlo yakınsaması](examples/monte_carlo_yakinsama.png)

**Yol erişilebilirliği** (itfaiyeden 138 toplanma alanına):

| N | Ortalama (%95 GA) | Medyan | Ulaşılamama (%95 GA) | En kötü %5 ortalaması (CVaR95) |
|---|---|---|---|---|
| 300 | 4.024 dk [4.020–4.029] | 3.511 | %0.024 [0.013–0.044] | 4.149 [4.109–4.188] |
| 500 | 4.025 [4.021–4.028] | 3.513 | %0.029 [0.019–0.045] | 4.140 [4.112–4.164] |
| 1.000 | 4.025 [4.023–4.028] | 3.513 | %0.025 [0.018–0.034] | 4.136 [4.122–4.150] |
| 2.000 | 4.026 [4.024–4.027] | 3.513 | %0.022 [0.018–0.029] | 4.136 [4.125–4.147] |
| 5.000 | 4.026 [4.024–4.027] | 3.513 | %0.023 [0.020–0.027] | 4.136 [4.130–4.143] |

- **Ortalama ve medyan 300'de zaten kararlı**; fark ancak üçüncü ondalıkta.
- **Nadir olaylar ve en kötü durum 300'de güvenilir değil**: 16 bağımsız 300'lük grupta ulaşılamama olasılığı %0.010 ile %0.041 arasında (4 kat fark), en kötü %5 ortalaması 4.12–4.16 dk. 1.000'de bu aralıklar %0.020–0.026 ve 4.13–4.14'e daralıyor.
- **Harita renkleri**: 300 senaryoda 1 toplanma alanının rengi 5.000'lik sonuçtan farklı; 500 ve üstünde fark yok.
- Bu nedenle `03`'ün varsayılan senaryo sayısı **1.000**'e çıkarıldı (5.000 senaryo ~1 dk sürüyor).

**Dağıtım simülasyonu** (Kadıköy, izinli personel + en ağır hasarlı önce; çok ağır hasarlı binalar):

| N | 72 saatte ulaşma, ortalama (%95 GA) | Medyan | En kötü %5 tekrar: 5. yüzdelik / ortalama (%95 GA) | Medyan ilk ulaşma (%95 GA) |
|---|---|---|---|---|
| 100 | %83.8 [82.0–85.6] | %84.3 | %69.4 / %65.9 [64.3–69.5] | 43.8 sa [42.8–44.8] |
| 300 | %83.2 [82.2–84.2] | %83.2 | %69.6 / %66.3 [64.7–68.4] | 44.5 sa [43.8–45.3] |
| 500 | %83.6 [82.8–84.4] | %83.4 | %69.6 / %66.1 [64.8–67.9] | 44.4 sa [43.9–45.0] |
| 1.000 | %84.1 [83.5–84.6] | %84.0 | %69.9 / %66.5 [65.5–67.7] | 44.2 sa [43.9–44.5] |
| 2.000 | %84.2 [83.8–84.6] | %84.1 | %69.5 / %66.6 [65.9–67.4] | 44.3 sa [44.1–44.6] |
| 5.000 | **%84.5** [84.2–84.7] | %84.4 | **%69.4 / %66.6** [66.2–67.1] | 44.1 sa [43.9–44.3] |

- **Ortalama sonuç sağlam**: ana simülasyonun 100 tekrarlık tahmini (%83.8) 5.000 tekrarın sonucundan (%84.5) 1 puandan az farklı, %95 GA ±1.8 puan. Senaryolar arası farklar (ör. nöbetçi %41 ↔ izinli %84) bu belirsizliğin çok üzerinde, karşılaştırmalar 100 tekrarda da geçerli.
- **En kötü durum**: tekrarların en kötü %5'inde çok ağır hasarlı binaların yalnızca **~%67'sine** 72 saatte ulaşılıyor (ortalama %84). Bu kuyruk tahmini 300 tekrarda ±2 puan, 1.000'de ±1 puan belirsiz; 16 bağımsız 300'lük grupta %64.9–67.9 arasında oynuyor.
- **Ulaşılamama olasılığı 0**: ekipler kapalı yolları enkaz üzerinden yürüyerek geçebildiği için saat ölçeğinde hiçbir bina tamamen ulaşılamaz kalmıyor.
- **Öneri**: karşılaştırmalar için 100–300 tekrar yeterli; en kötü %5 senaryo raporlanacaksa en az **1.000 tekrar** (`python src/05_kadikoy_dagitim_simulasyonu.py --tekrar 1000`, tek kombinasyon için `--sadece izinli_cagrisi:en_agir_once`).

## ✅ Model doğrulaması

Kadıköy için deprem sonrası gözlenmiş yol kapanması ya da kurtarma verisi yok; doğrudan "tahmin vs gerçek" karşılaştırması mümkün değil. Model değerlendirme literatüründeki ayrıma göre üç tamamlayıcı kontrol yapıldı (`src/10_model_dogrulama.py`, grafik [`examples/model_dogrulama.png`](examples/model_dogrulama.png), tablolar `data/processed/dogrulama/`):

![Model doğrulaması: stres testleri, senaryolar, gerçek olaylar](examples/model_dogrulama.png)
- **A, stres testleri:** model değişikliklere beklenen yönde ve makul büyüklükte tepki veriyor mu?
- **B, senaryo karşılaştırması:** aynı depremde kapanma mekanizması ne kadar fark yaratıyor?
- **C, örüntü kontrolü** ([Grimm vd. 2005](https://doi.org/10.1126/science.1116681)): model başka depremlerde gözlenen örüntüleri, o yerin hasar düzeyi verildiğinde üretebiliyor mu?

Dağıtım simülasyonu 300 tekrar, erişilebilirlik 1.000 senaryo; tüm koşular aynı rastgele tohumla.

### A. Stres testleri

| Değişiklik | Çok ağır hasarlılara 72 saatte ulaşma (izinli + en ağır önce) | Medyan ilk ulaşma | Toplanma alanlarına p90 (dk) |
|---|---|---|---|
| Temel | %83.2 ± 1.0 | 44.7 sa | 4.22 |
| Yol kapanma olasılığı +5 puan (her yol parçası) | %83.4 ± 1.0 | 45.0 sa | **4.76** (p90 > 7 dk alan %11 → %17) |
| Ekip sayısı ×2 | **%100** | 21.4 sa | – |
| Ekip sayısı ×0.5 | **%40.1** ± 0.9 | 92.4 sa | – |
| Bina başına kurtarma süresi 3 saat | %100 | 23.9 sa | – |
| Bina başına kurtarma süresi 9 saat | **%55.6** ± 0.7 | 65.6 sa | – |

- **Tüm tepkiler beklenen yönde.** Ekip sayısı ve kurtarma süresi dağıtım sonucunu güçlü biçimde değiştiriyor: medyan ilk ulaşmanın kurtarma süresine esnekliği ≈ 0.93, yani sistem kapasite sınırlı. Yol kapanmalarındaki artış ise yalnızca dakika ölçeğindeki erişimi etkiliyor (p90 +%13), saatlik dağıtımı değil (esneklik ≈ 0).
- **İç tutarlılık kontrolü:** ekip sayısını yarıya indirmek ile kurtarma süresini iki katına çıkarmak kapasiteyi aynı oranda düşürür. Model ikisinde de yakın sonuç veriyor: %40 ve %43 (12 saat, duyarlılık analizi). Küçük fark, daha az ekibin binalar arasında daha uzun yol gitmesinden kaynaklanıyor.
- **Doyma:** üst uçta (ekip ×2, 3 saat) tüm çok ağır hasarlı binalara 72 saat içinde ulaşılıyor; bu senaryolarda sınırlayıcı etken artık talep.

### B. Senaryo karşılaştırması (aynı deprem, farklı kapanma mekanizmaları)

| Senaryo | Alanlara p90 ort. (dk) | p90 > 7 dk alan | En kötü alan p90 | Ulaşılamama | 72 saatte ulaşma (izinli) | En kötü %5 tekrar |
|---|---|---|---|---|---|---|
| Normal yol ağı (kapanma yok) | 3.94 | %10.1 | 8.5 | %0 | %84.9 ± 1.0 | %66.8 |
| **Model: risk bazlı kapanma** | 4.22 | %10.9 | 8.8 | %0.02 | %83.2 ± 1.0 | %66.3 |
| Rastgele kapanma (aynı beklenen sayı) | 4.35 | %15.2 | 8.8 | %0 | %83.4 ± 1.0 | %66.6 |
| Mahalle bazında kümelenmiş hasar | 4.23 | %10.9 | 8.8 | **%0.14** | %84.9 ± 1.1 | %64.8 |
| Kritik yolların kapanması (hedefli) | **5.99** | **%31.9** | **10.7** | %0 | %85.0 ± 1.1 | %65.9 |
| Yüksek hasar (bina hasarı ×2) | 4.35 | %12.3 | 8.8 | %0.11 | **%39.2** ± 0.5 | %31.0 |

Kapanma mekanizmaları literatürden:
- rastgele arıza ile hedefli saldırı karşılaştırması ([Albert, Jeong & Barabási 2000](https://doi.org/10.1038/35019019));
- kümelenmiş hasar, yer hareketinin mekânsal korelasyonu ([Jayaram & Baker 2009](https://doi.org/10.1002/eqe.922)).

Kritik yollar, itfaiyelerden en hızlı rota ağacında en çok noktaya hizmet eden kenarlar.
- **Dakika ölçeğinde kapanma mekanizması önemli, sayısı değil.** Aynı sayıda (896) yol parçası kapandığında:
  - kritik yolların kapanması kötü durum süresini 4.2'den 6.0 dakikaya çıkarıyor ve 7 dakikayı aşan alanların payını üç katına (%11 → %32) yükseltiyor;
  - riskten bağımsız rastgele kapanma, risk bazlı modelden biraz daha kötü. Modelde kapanmalar yedekli dar sokaklarda yoğunlaşırken rastgele kapanma ana yolları da vuruyor.
- **Kümelenmiş hasar ortalamayı değil kuyruğu değiştiriyor**: ulaşılamama olasılığı 7 kat artıyor (%0.02 → %0.14) ve en kötü %5 tekrar %66.3'ten %64.8'e iniyor. Aynı mahallede birlikte kapanan sokaklar bazı alanları yalıtıyor.
- **Sık ağ hedefli saldırıya bile dayanıklı**: kritik yollar kapalıyken de hiçbir alan tamamen ulaşılamaz olmuyor.
- **Saatlik dağıtımda yol mekanizması belirleyici değil**: tüm kapanma senaryoları %83–85 arasında, güven aralıkları örtüşüyor. Normal ağ ile model arasındaki fark ~1.7 puan. Sonucu **hasar düzeyi** belirliyor: bina hasarı iki katına çıkınca %83 → %39.

### C. Gerçek olaylarla örüntü kontrolü

**C1 — Kobe 1995 ([Ieda vd.](https://www.osti.gov/etdeweb/biblio/594454)):** yol tıkanmasını belirleyen etkenler yıkılma oranı ve yol genişliğiydi; en ağır bölgelerde sokak bağlantılarının yaklaşık yarısı tıkalıydı.
- Model aynı örüntüyü üretiyor: 100 m'lik bir ara sokağın tıkanma olasılığı yıkılma oranıyla artıyor (%1 → %50 yıkılmada %3 → %82) ve yol genişledikçe azalıyor. Ara sokak > mahalle yolu > cadde > arter; %30 yıkılmada %62 / %37 / %24 / %13.
- Ağır hasarlı bir bölge için (%20–30 yıkılma) ara sokaklarda %46–62 tıkanma veriyor; bu Kobe'deki "yaklaşık yarısı" ile aynı büyüklükte.
- Kadıköy'ün İBB senaryosundaki yıkılma oranları (%0.5–3) bu eğrinin en alt ucunda.

**C2 — Antakya 2023 ([Awan vd. 2024](https://www.sciencedirect.com/science/article/abs/pii/S2212420924004680)):** depremden sonra 126 olay noktasının 101'inde (%80) acil durum rotası değişti (Kahramanmaraş'ta 35'te 28, %80).
- Modelde itfaiyelerden toplanma alanlarına en hızlı rotanın depremde bozulma olasılığı, bina hasarı 1–20 kat artırılarak hesaplandı:

  | Yıkılma oranı | %0.8 (Kadıköy, İBB) | %1.7 | %2.5 | %4.1 | %8.3 | %16.5 |
  |---|---|---|---|---|---|---|
  | Rotanın bozulma olasılığı | %39 | %50 | %59 | %72 | %87 | %96 |

- Model **%80'e yaklaşık %6 yıkılma oranında** ulaşıyor. Hatay il genelinde yıkılan bina oranı ~%6.7 (40 bin yıkılan, [ACAPS 2023](https://www.acaps.org/fileadmin/Data_Product/Main_media/20230502_acaps_briefing_note_turkiye_earthquake_and_flooding_impact_in_hatay_province.pdf)); Antakya merkezinde çok daha yüksek (tescilli yapıların %52'si yıkıldı).
- Yani model Antakya'nın hasar düzeyinde gözlenenle **aynı büyüklük sırasında, hatta biraz daha yüksek** (%87–96) rota bozulması öngörüyor. Bu, modelin yüksek hasarda kapanmaları **hafife almadığını, varsa biraz abarttığını** gösteriyor.
- Ölçüler birebir aynı değil: Awan vd. olay noktalarına giden rotaları uydu görüntüsüyle inceledi, model itfaiyeden toplanma alanlarına giden rotaları ve bağımsız kapanmaları kullanıyor.

**C3 — Kurtarma zamanlaması:**

| Kaynak | Ölçü | Değer |
|---|---|---|
| Model, + izinli personel | çok ağır hasarlı binaya ilk ekibin varışı, medyan | 44 saat |
| Model, + 10 dış ekip | aynı | 36 saat |
| Model, yalnızca nöbetçi vardiya | aynı | 87 saat |
| Haiti 2010 ([Macintyre vd. 2011](https://www.researchgate.net/publication/50226590)) | kurtarılanların medyan çıkarılma süresi | 50 saat (2.1 gün) |
| Ermenistan 1988 ([Macintyre vd. 2006](https://pubmed.ncbi.nlm.nih.gov/16602260/)) | canlı kurtarılanların ilk 24 saatteki payı | %89 |
| Model, + izinli personel | çok ağır hasarlı binalara ilk 24 saatte ulaşma | %27 |

- Profesyonel ekiplerin zaman çizelgesi literatürle **aynı büyüklük sırasında**: model 36–44 saat, Haiti'de 50 saat.
- İlk 24 saatte ise model literatürün çok gerisinde (%27'ye karşı %89). Literatürdeki erken kurtarmaların çoğunu **komşular ve yakınlar** yapıyor; model yalnızca itfaiye ekiplerini içeriyor. Bu, modelin ilk saatlerde **kötümser** olduğu bilinen bir sınırlama.

### Doğrulamanın sonucu

- **Güvenilen:** ekipler, kurtarma süresi ve hasar düzeyindeki değişikliklere modelin tepkisi beklenen yönde ve iç tutarlı. Senaryolar arası **karşılaştırmalar** (dağıtım kuralı, izinli personel, takviye, tsunami) model belirsizliğinin çok üzerinde. Yol tıkanması mekanizması başka depremlerde gözlenen örüntüleri ve büyüklükleri üretiyor.
- **Dikkat edilmesi gereken:** mutlak değerler (ör. "%84") kurtarma süresi, çalışma saati ve ekip sayısı varsayımlarına çok duyarlı. Kadıköy'ün kendisi için gözlem verisi yok. Yüksek hasarda rota bozulması belki biraz abartılıyor. İlk 24 saat, vatandaş kurtarması olmadığı için kötümser.

## ⚠️ Sınırlamalar

- **Doğrulama dolaylı**: Kadıköy için gözlem verisi yok; doğrulama stres testleri, senaryo karşılaştırması ve başka depremlerdeki örüntülerle (Kobe 1995, Antakya 2023, Haiti 2010) yapıldı. Bu karşılaştırmalarda ölçüler birebir aynı değil.
- **Parametreler**: 25 model parametresinin 13'ü saf varsayım (ayrıca 3 doğrulama test parametresi); sonucu en çok belirleyen üç parametre literatüre dayanıyor ama aralıkları geniş (duyarlılık analizi). Sonuçlar mutlak tahmin değil, senaryolar arası karşılaştırma için uygundur.
- **Tsunami**:
  - Su basma alanı dalga dinamiği içermeyen bir küvet yaklaşımı. Mahalle düzeyinde İBB'nin alan ve ortalama derinliğine uyuyor; maksimum derinlikler İBB'nin yaklaşık yarısı. Sokak ölçeğinde kesin değil.
  - Yükseklik modeli bina ve ağaç yüksekliklerini içeren bir yüzey modeli (DSM).
  - Yalnızca Kadıköy'ün 8 kıyı mahallesi için kalibrasyon verisi var; komşu ilçe kıyıları (Üsküdar, Maltepe) taşkınsız kabul edildi.
  - Bina kırılganlık değerleri varsayım (biçim Suppasri vd. 2013 ile uyumlu, sayılar doğrulanmadı). Sonuç bu varsayıma çok duyarlı: LSY'de beklenen yıkılma 61 ile 333 arasında değişiyor.
  - Binaların derinliği mahalle dağılımından rastgele atanıyor (bina konumu değil); akıntı hızı ve sürüklenen enkazın etkisi yok.
  - Tahliye ve can kaybı modellenmedi. Tsunami olasılığı değil, "olursa ne olur" senaryoları karşılaştırılıyor.
- **Deniz senaryosu**: Kadıköy/Bostancı iskeleleri için deprem hasar olasılığına dair kaynak bulunamadı (%30 varsayım). Deniz ekiplerinin varış zamanı karayoluyla aynı (24. saat) alındı. Gemilerle yaralı tahliyesi, yüzer hastane ve halkın denizden tahliyesi kapsam dışı.
- **Dağıtım simülasyonu**: hayatta kalma eğrisi yok (yalnızca ilk ulaşma süresi ölçülür); bir binaya tek ekip gider; yol açma çalışmaları ve zamanla açılan yollar modellenmez; olay konumları mahalledeki rastgele yol noktalarıdır (bina konumu değil). Takviye senaryoları örnektir, resmî plan değildir.
- **Kapasite**: istasyon başına araç/personel resmî değil, İstanbul toplamından tahmin. Deprem sonrası yangınlar ayrı modellenmedi (yangın araçlarının yarısı kurtarmaya ayrılıyor varsayımı). Vatandaşların ilk saatlerde yaptığı kurtarma yok (kötümser).
- Yol ağı ilçe sınırının 4.5 km dışına kadar indirilir. Bu alanın dışındaki istasyonlara (ör. Maltepe) kuş uçuşu daha yakın mahalleler talebe dahil edilmez.
- Kadıköy için indirilebilir **sıvılaşma** verisi bulunamadı; zemin etkisi yalnızca boru hasarı yoğunluğuyla dolaylı temsil ediliyor.
- Monte Carlo erişilebilirlik analizi ekibin kapanmaları bildiğini varsayar (iyimser). Gerçekçi simülasyon yalnızca örnek rotalar için yapıldı.
- Toplanma alanı listesi 2021 tarihlidir; 14 alan doğrulanmamış, 1 alan (Kuruçeşme Parkı) konumlandırılamamıştır.
- 112 istasyonları açık veride yok (yalnızca 1 istasyon bulundu).
- İstanbul genelinde 14 mahallenin OSM'de poligonu yok (Kadıköy'de eksik yok).

## 🔭 Gelecek çalışmalar

- En etkili parametreleri (bina başına ekip-saat, fiilî çalışma düzeni, izinli personel katılımı) 2023 Kahramanmaraş depremi raporlarıyla kalibre etmek
- İstasyon başına gerçek araç/personel verisini İBB İtfaiyesi'nden talep etmek
- Ek ekiplerin en iyi konumunu bulmak (max-coverage / p-median): parklar, toplanma alanları ve Bostancı iskelesi aday noktalar olarak
- Hayatta kalma eğrisi ekleyerek "en yakın önce" ve "en ağır önce" kurallarını kurtarılan can sayısı üzerinden karşılaştırmak; yangın olaylarını eklemek
- Tsunami bina kırılganlığını kaynaktaki tablolarla doğrulamak; bina konumlarını (OSM bina izleri) kullanmak; Üsküdar ve Maltepe kıyılarını İBB'nin ilçe kitapçıklarıyla kalibre etmek
- Yöntemi diğer ilçelere genişletmek (`01` zaten tüm İstanbul'u kapsıyor)

## Streamlit linki:http://127.0.0.1:8501/

## 📜 Lisans

MIT — ayrıntılar için [LICENSE](LICENSE). Veriler kendi lisanslarına tabidir (İBB Açık Veri Lisansı, ODbL/OpenStreetMap).

---

## 🇬🇧 English summary

A post-earthquake accessibility, capacity and dispatch model for Kadıköy, Istanbul. It combines the real OSM road network, İBB's 7.5 Mw earthquake-scenario damage estimates joined with building-stock data, İBB fire stations, hospitals and official first-degree emergency roads, and the district's 153 official assembly areas (geocoded and verified). Every street gets a closure probability. A 1,000-scenario Monte Carlo estimates fire-station and hospital access times to every assembly area, and an event-based dispatch simulation follows teams from building to building over ten days. Tsunami scenarios (calibrated to İBB–METU tables) add flooded roads, unusable piers and extra collapsed buildings.

All 25 physical and behavioural parameters live in one table with source type (data / literature / assumption), source links and low / medium / high values. A one-at-a-time sensitivity analysis and a Monte Carlo convergence study (N = 300 … 5,000) are included. A Streamlit decision-support dashboard (`app/dashboard.py`) presents scenario and neighbourhood selection, a road-closure map, shortest-vs-most-reliable route comparison with a live Monte Carlo check, accessibility tables, Monte Carlo results and team-dispatch scenarios with a what-if calculator. Repository: https://github.com/kantoglubora-design/Kadik-y_deprem_yardim_rotasi

Validation has three parts, since no observed post-earthquake data exist for Kadıköy:
- **Stress tests:** teams ×2 / ×0.5, rescue time 3 / 9 h, road closure +5 points. All responses go the expected way and are internally consistent.
- **Scenario comparison:** same earthquake; no closures, risk-based, random, spatially clustered, targeted closure of critical roads, damage ×2.
- **Pattern-oriented checks against real events:**
  - Kobe 1995: blockage rises with collapse rate and falls with road width.
  - Antakya 2023: the model reproduces the observed 80% of emergency routes changing at ~6% building collapse, close to Hatay's province-wide 6.7%.
  - Rescue timing: model median first arrival of 36–44 h, against a 50 h median extrication in Haiti.

Key findings: the dense street grid keeps assembly areas reachable within minutes, so road closures matter little. The real bottleneck is rescue capacity. With off-duty firefighters recalled at hour 6 and the most heavily damaged buildings prioritised, ~84% of collapsed buildings get a first team within 72 hours, but only ~35% in eastern Kadıköy (Bostancı, Kozyatağı). The result is driven mainly by rescue time per building, daily working hours and off-duty staff turnout. A landslide-driven tsunami (LSY) drops the 72-hour figure to ~47%, concentrated on the station with the least capacity. Averages are stable at 300 scenarios, but rare events and worst-case (5%) figures need at least 1,000.

**Stack:** Python, OSMnx, NetworkX, SciPy, GeoPandas, Rasterio, Folium, Matplotlib.
