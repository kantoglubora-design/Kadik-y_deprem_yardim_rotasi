# -*- coding: utf-8 -*-
"""
ZEYTINBURNU - GERCEK OSM YOL AGI + GERCEK DEPREM RISK VERISI

Bu script INTERNET ERISIMI gerektirir:
  - OpenStreetMap sunucularindan gercek yol agi indirir (osmnx)
  - GitHub'dan gercek mahalle sinir poligonlarini indirir
Bu yuzden bu chat ortaminda degil, KENDI BILGISAYARINDA veya
Google Colab'da calistirilmali.

Gereken dosya (script ile AYNI klasorde olmali):
  istanbul_mahalle_risk_skorlari.csv   <- daha once ureттigimiz, tum
                                          Istanbul icin temizlenmis risk verisi

Kurulum:
    pip install osmnx networkx folium shapely requests

Kullanim:
    python zeytinburnu_gercek_osm_risk_rota.py
"""

import re
import csv
import json

import requests
import osmnx as ox
import networkx as nx
import folium
from shapely.geometry import shape, Point

ILCE_ADI_OSM = "Zeytinburnu, Istanbul, Turkey"   # ox.graph_from_place icin
ILCE_ADI_CSV_FILTRE = "zeytinburnu"              # risk CSV'sinde filtrelemek icin (kucuk harf, karsilastirma icin)
RISK_CSV = "istanbul_mahalle_risk_skorlari.csv"
MAHALLE_GEOJSON_RAW_URL = (
    "https://raw.githubusercontent.com/sahircansurmeli/"
    "istanbul-geojson/master/mahalle_geojson.json"
)

# -----------------------------------------------------------------
# 1) GERCEK RISK VERISINI YUKLE (daha once urettigimiz CSV'den)
# -----------------------------------------------------------------
print("1/5 - Risk CSV'si okunuyor...")
mahalle_risk = {}  # temiz_mahalle_adi (kucuk harf) -> risk skoru (0-1)
with open(RISK_CSV, encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for row in reader:
        if row["temiz_ilce_adi"].strip().lower() == ILCE_ADI_CSV_FILTRE:
            ad = row["temiz_mahalle_adi"].strip().lower()
            mahalle_risk[ad] = float(row["ilce_ici_goreceli_risk"])

if not mahalle_risk:
    raise SystemExit(
        f"'{ILCE_ADI_CSV_FILTRE}' icin risk verisi bulunamadi. "
        f"CSV'deki 'temiz_ilce_adi' kolonunu kontrol et."
    )

print(f"   {len(mahalle_risk)} mahalle icin risk skoru yuklendi:")
for ad, risk in sorted(mahalle_risk.items(), key=lambda x: -x[1]):
    print(f"     {ad:20s} risk={risk:.2f}")

# -----------------------------------------------------------------
# 1b) ZEMIN SIVILASMA RISKI (literatur kaynakli, mahalle bazinda)
# -----------------------------------------------------------------
# IBB'nin sivilasma haritasi (depremzemin.ibb.istanbul mikrobolgeleme
# raporlari) yalnizca statik PDF olarak yayinlanmis; indirilebilir bir
# vektor/GIS katmani bulunmuyor. Bunun yerine, Zeytinburnu icin yapilmis
# ve isim isim mahalle belirten bir jeoteknik/deprem risk raporundan
# (Haberturk'te aktarilan Zeytinburnu Deprem Risk Raporu) yararlaniyoruz:
#
#   "...eski Cirpici deresinin terkedilmis bataklik alanina kurulmus olan
#    Cirpici, Veli Efendi, Sumer mahallelerinin hemen hemen tamami ile...
#    eski su depolarinin bataklik alaninda kalan ve bir kismi yapay dolgu
#    sahasi olan Kazlicesme mahallesi... litoloji ve taban suyu seviyesinin
#    sivilasmaya uygun sartlar saglamasindan dolayi hasar bakimindan en
#    riskli alanlari olusturmaktadir."
#   Kaynak: https://www.haberturk.com/zeytinburnu-deprem-risk-haritasi-...-3567475/17
#
# Bu, genel bir kiyiya-yakinlik varsayimindan cok daha guclu bir kaynak
# cunku doğrudan zeminin jeolojik/hidrolojik gecmisine (eski dere yatagi,
# eski bataklik, yapay dolgu) dayaniyor.
SIVILASMA_RISKLI_MAHALLELER = {"çırpıcı", "veliefendi", "sümer", "kazlıçeşme"}
SIVILASMA_YUKSEK_SKOR = 1.0
SIVILASMA_DUSUK_SKOR = 0.15  # digerleri icin tamamen sifir degil (ikincil etkiler olabilir)

sivilasma_riski = {
    ad: (SIVILASMA_YUKSEK_SKOR if ad in SIVILASMA_RISKLI_MAHALLELER else SIVILASMA_DUSUK_SKOR)
    for ad in mahalle_risk
}
print(f"\n   Sivilasma riski yuksek isaretlenen mahalleler (literatur kaynakli): "
      f"{sorted(SIVILASMA_RISKLI_MAHALLELER)}")

# Bina hasar riski (IBB senaryosu) ile sivilasma riskini (literatur) birlestirip
# tek bir kompozit risk skoru olusturuyoruz. Agirliklari kendi yargina gore
# degistirebilirsin -- burada ikisine esit agirlik verdik.
AGIRLIK_BINA_HASARI = 0.5
AGIRLIK_SIVILASMA = 0.5
toplam_risk = {
    ad: AGIRLIK_BINA_HASARI * mahalle_risk[ad] + AGIRLIK_SIVILASMA * sivilasma_riski[ad]
    for ad in mahalle_risk
}
print("\n   Kompozit risk skoru (bina hasari + sivilasma):")
for ad, r in sorted(toplam_risk.items(), key=lambda x: -x[1]):
    bayrak = " <- SIVILASMA RISKLI" if ad in SIVILASMA_RISKLI_MAHALLELER else ""
    print(f"     {ad:20s} bina={mahalle_risk[ad]:.2f}  sivilasma={sivilasma_riski[ad]:.2f}"
          f"  toplam={r:.2f}{bayrak}")

# -----------------------------------------------------------------
# 2) GERCEK MAHALLE SINIRLARINI GITHUB'DAN INDIR VE DUZELT
# -----------------------------------------------------------------
print("\n2/5 - Mahalle sinirlari GitHub'dan indiriliyor...")
resp = requests.get(MAHALLE_GEOJSON_RAW_URL, timeout=60)
resp.raise_for_status()
ham_metin = resp.text

# NOT: Bu kaynak dosyada bazen iki Feature objesi arasinda virgul eksik
# oluyor (kaynak veride bilinen bir sorun). Otomatik onariyoruz.
duzeltilmis, n_duzeltme = re.subn(
    r'}\n(\s*){\n(\s*)"type": "Feature"',
    r'},\n\1{\n\2"type": "Feature"',
    ham_metin,
)
geo = json.loads(duzeltilmis)
print(f"   {len(geo['features'])} mahalle poligonu indirildi "
      f"({n_duzeltme} JSON hatasi otomatik duzeltildi).")

zeytinburnu_polys = {}
for feat in geo["features"]:
    disp = feat["properties"].get("display_name", "")
    if "Zeytinburnu" not in disp:
        continue
    ad = disp.split(",")[0].replace(" Mahallesi", "").strip().lower()
    zeytinburnu_polys[ad] = shape(feat["geometry"])

print(f"   Zeytinburnu icin {len(zeytinburnu_polys)} mahalle poligonu bulundu.")
eksik = set(mahalle_risk) - set(zeytinburnu_polys)
if eksik:
    print(f"   UYARI: risk verisi olup poligonu bulunamayan mahalleler: {eksik}")

# -----------------------------------------------------------------
# 3) GERCEK OSM YOL AGINI INDIR
# -----------------------------------------------------------------
print(f"\n3/5 - '{ILCE_ADI_OSM}' icin OSM yol agi indiriliyor "
      f"(bu birkac dakika surebilir)...")
G = ox.graph_from_place(ILCE_ADI_OSM, network_type="drive")
print(f"   Indirildi: {len(G.nodes)} dugum, {len(G.edges)} kenar.")

# -----------------------------------------------------------------
# 4) HER YOL KENARINA GERCEK MAHALLE RISK SKORUNU ATA
# -----------------------------------------------------------------
print("\n4/5 - Risk skorlari yol aginda kenarlara atanıyor...")

def mahalle_bul(lat, lon):
    pt = Point(lon, lat)  # GeoJSON sirasi: (lon, lat)
    for ad, poly in zeytinburnu_polys.items():
        if poly.contains(pt):
            return ad
    return None

eslesen_kenar = 0
for u, v, k, data in G.edges(keys=True, data=True):
    y1, x1 = G.nodes[u]["y"], G.nodes[u]["x"]
    y2, x2 = G.nodes[v]["y"], G.nodes[v]["x"]
    orta_lat, orta_lon = (y1 + y2) / 2, (x1 + x2) / 2
    mahalle = mahalle_bul(orta_lat, orta_lon)
    # NOT: Artik sadece bina hasar riskini degil, sivilasma riskiyle
    # birlesmis kompozit skoru kullaniyoruz. Bilinmeyen/eslesmeyen
    # mahalleler icin (orn. Telsiz -- poligonu eksik) hem bina hem
    # sivilasma icin orta-dusuk bir varsayilan deger kullaniliyor.
    risk = toplam_risk.get(mahalle, 0.3)
    if mahalle:
        eslesen_kenar += 1
    data["mahalle"] = mahalle
    data["bina_hasar_riski"] = mahalle_risk.get(mahalle, 0.3)
    data["sivilasma_riski"] = sivilasma_riski.get(mahalle, SIVILASMA_DUSUK_SKOR)
    data["risk"] = risk
    data["risk_weight"] = data["length"] * (1 + 3 * risk)

print(f"   {eslesen_kenar}/{len(G.edges())} kenar bir Zeytinburnu mahallesiyle eslesti.")

# -----------------------------------------------------------------
# 5) ROTALARI HESAPLA VE HARITAYA CIZ
# -----------------------------------------------------------------
print("\n5/5 - Rotalar hesaplaniyor ve harita olusturuluyor...")

# --- KAYNAK: gercek bir acil mudahale noktasi ---
# Google Places'ten dogrulanmis gercek koordinatlar. Ihtiyaca gore
# asagidaki sozlukten farkli bir kaynak secebilir veya yeni ekleyebilirsin.
GERCEK_KAYNAK_NOKTALARI = {
    "Zeytinburnu Itfaiye Amirligi": (40.9932319, 28.9130246),   # Kazlicesme
    "Avrasya Hospital": (41.0032387, 28.9066741),               # Bestelsiz
    "Hospital Sante Plus": (40.9984581, 28.8943148),            # Cirpici
    "Yedikule Ermeni Hastanesi": (40.9940603, 28.9148184),      # Kazlicesme
}
KAYNAK_ADI = "Zeytinburnu Itfaiye Amirligi"
KAYNAK_LAT, KAYNAK_LON = GERCEK_KAYNAK_NOKTALARI[KAYNAK_ADI]

# --- HEDEF: en yuksek riskli (ve poligonu bilinen) mahallenin merkezi ---
# NOT: IBB'nin resmi "afet toplanma alani" veri seti toplu indirilebilir
# durumda degil (yalnizca sehirharitasi.ibb.gov.tr uzerinden tekil
# sorgulanabiliyor). Bu yuzden hedefi, gercek risk verisine gore en riskli
# mahallenin merkez noktasi olarak - yardimin en cok ihtiyac duyulacagi yer
# varsayimiyla - dinamik olarak hesapliyoruz. Belirli bir toplanma alanin
# koordinatini biliyorsan HEDEF_LAT/HEDEF_LON'u dogrudan onunla degistirebilirsin.
en_riskli_mahalle = max(
    (ad for ad in toplam_risk if ad in zeytinburnu_polys),
    key=lambda ad: toplam_risk[ad],
)
merkez_nokta = zeytinburnu_polys[en_riskli_mahalle].centroid
HEDEF_LAT, HEDEF_LON = merkez_nokta.y, merkez_nokta.x
print(f"   Kaynak: {KAYNAK_ADI} ({KAYNAK_LAT:.5f}, {KAYNAK_LON:.5f})")
print(f"   Hedef:  {en_riskli_mahalle.title()} mahallesi merkezi "
      f"(bina={mahalle_risk[en_riskli_mahalle]:.2f}, "
      f"sivilasma={sivilasma_riski[en_riskli_mahalle]:.2f}, "
      f"toplam={toplam_risk[en_riskli_mahalle]:.2f}) "
      f"({HEDEF_LAT:.5f}, {HEDEF_LON:.5f})")

orig = ox.distance.nearest_nodes(G, X=KAYNAK_LON, Y=KAYNAK_LAT)
dest = ox.distance.nearest_nodes(G, X=HEDEF_LON, Y=HEDEF_LAT)

route_short = nx.shortest_path(G, orig, dest, weight="length")
route_safe = nx.shortest_path(G, orig, dest, weight="risk_weight")

def rota_uzunlugu(route, key):
    toplam = 0
    for i in range(len(route) - 1):
        kenarlar = G.get_edge_data(route[i], route[i + 1])
        toplam += min(e[key] for e in kenarlar.values())
    return toplam

print(f"\n   En kisa rota   -> mesafe: {rota_uzunlugu(route_short, 'length'):.0f} m")
print(f"   En guvenli rota -> mesafe: {rota_uzunlugu(route_safe, 'length'):.0f} m")

# --- Deprem senaryosu: yol KAPANMASINI ne belirler? ---
# Bina hasari "kac kisi etkilenir"i gosterir, ama bir yolun depremde fiziksel
# olarak kapanmasini (asfalt catlamasi, zeminin kaymasi/batmasi, boru patlamasi)
# asil sivilasma tetikler. Bu yuzden kapanma olasiligini, cogunlukla sivilasma
# riskine dayanan ayri bir agirlikla hesapliyoruz (enkaz/bina yikintisinin da
# yolu tikayabilecegini hesaba katmak icin kucuk bir bina-hasar payi ekledik).
AGIRLIK_KAPANMA_SIVILASMA = 0.7
AGIRLIK_KAPANMA_BINA = 0.3

def deprem_senaryosu_rotasi(G, orig, dest, kapanma_orani=0.15):
    G_sim = G.copy()

    def kapanma_riski(edge_data):
        return (AGIRLIK_KAPANMA_SIVILASMA * edge_data["sivilasma_riski"]
                + AGIRLIK_KAPANMA_BINA * edge_data["bina_hasar_riski"])

    kenarlar = sorted(G_sim.edges(keys=True, data=True),
                       key=lambda e: kapanma_riski(e[3]), reverse=True)
    kapanacak = int(len(kenarlar) * kapanma_orani)
    for u, v, k, data in kenarlar[:kapanacak]:
        G_sim[u][v][k]["risk_weight"] = float("inf")
    try:
        return nx.shortest_path(G_sim, orig, dest, weight="risk_weight")
    except nx.NetworkXNoPath:
        return None

route_deprem = deprem_senaryosu_rotasi(G, orig, dest, kapanma_orani=0.15)
if route_deprem:
    print(f"   Deprem senaryosu rotasi (sivilasma agirlikli kapanma) -> mesafe: "
          f"{rota_uzunlugu(route_deprem, 'length'):.0f} m")
else:
    print("   Deprem senaryosunda alternatif rota BULUNAMADI.")

# --- Harita ---
merkez_lat = (KAYNAK_LAT + HEDEF_LAT) / 2
merkez_lon = (KAYNAK_LON + HEDEF_LON) / 2
m = folium.Map(location=[merkez_lat, merkez_lon], zoom_start=14, tiles="CartoDB positron")


def renk(risk):
    if risk > 0.66:
        return "#c0392b"
    elif risk > 0.33:
        return "#e67e22"
    return "#27ae60"


for ad, poly in zeytinburnu_polys.items():
    risk = toplam_risk.get(ad, 0)
    sivilasma_flag = ad in SIVILASMA_RISKLI_MAHALLELER
    geojson_data = {
        "type": "Feature",
        "properties": {"name": ad, "risk": round(risk, 2)},
        "geometry": poly.__geo_interface__,
    }
    folium.GeoJson(
        geojson_data,
        style_function=lambda feat, r=risk, s=sivilasma_flag: {
            "fillColor": renk(r), "color": "#000080" if s else "#555",
            "weight": 3 if s else 1,
            "dashArray": "6,4" if s else None,
            "fillOpacity": 0.30,
        },
        tooltip=(f"{ad.title()} (toplam risk: {risk:.2f}"
                 f"{' | SIVILASMA RISKLI ZEMIN' if sivilasma_flag else ''})"),
    ).add_to(m)


def rotayi_ciz(route, color, label):
    coords = [(G.nodes[n]["y"], G.nodes[n]["x"]) for n in route]
    folium.PolyLine(coords, color=color, weight=5, opacity=0.9, tooltip=label).add_to(m)


rotayi_ciz(route_short, "blue", "En kisa rota (mesafe bazli)")
rotayi_ciz(route_safe, "purple", "En guvenli rota (gercek risk verisiyle)")
if route_deprem:
    rotayi_ciz(route_deprem, "red", "Deprem senaryosu rotasi (yol kapanmalariyla)")

folium.Marker([G.nodes[orig]["y"], G.nodes[orig]["x"]],
              tooltip=f"Kaynak: {KAYNAK_ADI}",
              icon=folium.Icon(color="black", icon="fire", prefix="fa")).add_to(m)
folium.Marker([G.nodes[dest]["y"], G.nodes[dest]["x"]],
              tooltip=f"Hedef: {en_riskli_mahalle.title()} (en riskli mahalle)",
              icon=folium.Icon(color="darkred", icon="exclamation-triangle", prefix="fa")).add_to(m)

m.save("zeytinburnu_gercek_osm_risk_haritasi.html")
print("\nTAMAMLANDI. Harita kaydedildi: zeytinburnu_gercek_osm_risk_haritasi.html")
print("Mavi: en kisa rota | Mor: en guvenli rota | Kirmizi: deprem senaryosu rotasi")
