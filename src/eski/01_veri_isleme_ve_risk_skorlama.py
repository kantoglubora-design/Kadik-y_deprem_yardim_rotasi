# -*- coding: utf-8 -*-
"""
TUM ISTANBUL ICIN DEPREM RISK VERISI ISLEME MODULU

Bu script:
1. IBB'nin tum ilceler/mahalleler icin deprem senaryosu CSV'sini okur
   (CSV'de Turkce karakterler bozuk encode edilmis -- ISO-8859-9/Windows-1254
   ile yazilmis bir dosyanin UTF-8 sanilarak okunmasindan kaynaklaniyor)
2. Bu bozuk isimleri, gercek mahalle sinir poligonlariyla (GeoJSON) eslestirir
3. Her mahalle icin bir risk skoru hesaplar (ilce icinde goreceli, 0-1)
4. Sonucu temiz bir CSV olarak disari yazar
5. Herhangi bir ilce icin risk-agirlikli yol agi kurmaya yarayan genel bir
   fonksiyon sunar (build_district_risk_graph)

Kullanim:
    python tum_ilceler_risk_analizi.py
"""

import csv
import json
import re
import difflib
from collections import defaultdict

import networkx as nx
import folium
from shapely.geometry import shape, Point

CSV_PATH = "deprem_senaryosu_tum_ilceler.csv"
GEOJSON_PATH = "istanbul-geojson/mahalle_fixed.json"

# -----------------------------------------------------------------
# TURKCE KARAKTER ESLESTIRME MANTIGI
# -----------------------------------------------------------------
# CSV'deki bozulma tek-bayt Turkce kodlamadan (ISO-8859-9) kaynaklaniyor:
# her Turkce'ye ozgu harf (Ç,Ğ,İ,Ö,Ş,Ü ve kucukleri) tek bir "?" (replacement
# character) ile degistirilmis, diger tum harfler (A-Z, boslukl, rakam) aynen
# kalmis. Bu yuzden karakter KONUMU ve UZUNLUK korunuyor.
#
# Stratejimiz: gercek ismi (GeoJSON'dan) de ayni sekilde "bozarak" (Turkce'ye
# ozgu harfleri "?" ile degistirerek) CSV'deki bozuk isimle birebir
# karsilastirilabilir hale getiriyoruz.

TR_UPPER_MAP = str.maketrans({"i": "İ", "ı": "I"})
TURKCE_OZEL_HARFLER = set("ÇĞİÖŞÜçğıöşü")
REPLACEMENT_CHAR = "\ufffd"  # CSV'deki bozuk karakter ("?")


def turkce_buyuk_harf(s: str) -> str:
    """Turkce kurallarina gore buyuk harfe cevirir (i -> İ, ı -> I)."""
    return s.translate(TR_UPPER_MAP).upper()


def bul_iskelet(s: str) -> str:
    """Turkce'ye ozgu harfleri REPLACEMENT_CHAR ile degistirip, alfanumerik
    olmayan karakterleri (bosluk, nokta, tire) kaldirir. CSV'deki bozuk
    stringle dogrudan karsilastirilabilecek bir 'iskelet' uretir."""
    s = turkce_buyuk_harf(s)
    s = "".join(REPLACEMENT_CHAR if ch in TURKCE_OZEL_HARFLER else ch for ch in s)
    s = re.sub(r"[^A-Z0-9\ufffd]", "", s)
    return s


def bul_iskelet_csv(s: str) -> str:
    """CSV'den gelen (zaten buyuk harf ve bozuk) stringi ayni sekilde
    normalize eder -- yalnizca alfanumerik olmayanlari kaldirir."""
    return re.sub(r"[^A-Z0-9\ufffd]", "", s)


# -----------------------------------------------------------------
# 1) CSV'Yİ OKU
# -----------------------------------------------------------------
csv_rows = []
with open(CSV_PATH, encoding="utf-8") as f:
    reader = csv.DictReader(f, delimiter=";")
    for row in reader:
        csv_rows.append(row)

print(f"CSV'den {len(csv_rows)} mahalle satiri okundu "
      f"({len(set(r['ilce_adi'] for r in csv_rows))} ilce).")

# -----------------------------------------------------------------
# 2) GEOJSON'U YUKLE VE ISKELET-ANAHTAR SOZLUGU OLUSTUR
# -----------------------------------------------------------------
with open(GEOJSON_PATH, encoding="utf-8") as f:
    geo = json.load(f)

# iskelet(ilce+mahalle) -> feature listesi (bazen birden fazla olabilir)
geo_index = defaultdict(list)
# ilce bazinda mahalle iskeletleri (fuzzy fallback icin)
geo_by_ilce = defaultdict(list)  # ilce_iskelet -> [(mahalle_iskelet, feature)]
# ilceden bagimsiz, sadece mahalle ismine gore global indeks (son care fallback)
global_mahalle_index = defaultdict(list)

for feat in geo["features"]:
    disp = feat["properties"].get("display_name", "")
    addr = feat["properties"].get("address", {})
    parcalar = [p.strip() for p in disp.split(",")]
    if len(parcalar) < 2:
        continue
    mahalle_ham = parcalar[0].replace(" Mahallesi", "").replace(" Mahalles", "")

    # ILCE BILGISINI ADRES ALANLARINDAN AL (display_name'deki sabit pozisyon
    # yerine) -- cunku bazi mahallelerde (orn. Arnavutkoy'un bir kismi) OSM
    # verisinde ilce bilgisi display_name'de eksik/kaydirilmis geliyor.
    # Oncelik sirasi: town > suburb > city_district > county > village
    # (mahalle isminin kendisiyle ayni olan alanlari eleyerek)
    ilce_ham = None
    for alan in ("town", "suburb", "city_district", "county", "village"):
        deger = addr.get(alan)
        if deger and deger.strip() != mahalle_ham and "Mahalle" not in deger:
            ilce_ham = deger
            break

    mahalle_isk = bul_iskelet(mahalle_ham)
    if ilce_ham:
        ilce_isk = bul_iskelet(ilce_ham)
        geo_index[(ilce_isk, mahalle_isk)].append(feat)
        geo_by_ilce[ilce_isk].append((mahalle_isk, feat))

    # Ilce bilgisi olsun olmasin, GLOBAL bir mahalle-adi indeksi de tutuyoruz.
    # Bu, ilce eslesmesi basarisiz oldugunda ve mahalle adi Istanbul genelinde
    # TEK ise (orn. "Kazlicesme" gibi az rastlanan isimler) son bir eslestirme
    # imkani sunar.
    global_mahalle_index[mahalle_isk].append(feat)

print(f"GeoJSON'dan {len(geo['features'])} mahalle poligonu indekslendi.")

# -----------------------------------------------------------------
# 3) CSV SATIRLARINI GEOJSON POLIGONLARIYLA ESLESTIR
# -----------------------------------------------------------------
tam_eslesme = 0
bulanik_eslesme = 0
global_eslesme = 0
eslesmedi = 0
eslesme_sonucu = []  # her satir icin (row, feature_or_None, yontem)

for row in csv_rows:
    ilce_isk = bul_iskelet_csv(row["ilce_adi"])
    mahalle_isk = bul_iskelet_csv(row["mahalle_adi"])

    feats = geo_index.get((ilce_isk, mahalle_isk))
    if feats:
        eslesme_sonucu.append((row, feats[0], "tam"))
        tam_eslesme += 1
        continue

    # Bulanik eslesme: ayni ilce icindeki mahalle isimleriyle benzerlik ara
    adaylar = geo_by_ilce.get(ilce_isk, [])
    if adaylar:
        en_iyi = max(
            adaylar,
            key=lambda pair: difflib.SequenceMatcher(None, mahalle_isk, pair[0]).ratio(),
        )
        skor = difflib.SequenceMatcher(None, mahalle_isk, en_iyi[0]).ratio()
        if skor >= 0.72:
            eslesme_sonucu.append((row, en_iyi[1], f"bulanik({skor:.2f})"))
            bulanik_eslesme += 1
            continue

    # Son care: mahalle adi Istanbul genelinde TEK basina yeterince ayirt
    # ediciyse (global indekste tek bir aday varsa), ilce eslesmesi olmadan
    # da kabul et.
    global_adaylar = global_mahalle_index.get(mahalle_isk, [])
    if len(global_adaylar) == 1:
        eslesme_sonucu.append((row, global_adaylar[0], "global-tekil"))
        global_eslesme += 1
        continue

    eslesme_sonucu.append((row, None, "yok"))
    eslesmedi += 1

print(f"\n=== ESLESTIRME SONUCU ===")
print(f"Tam eslesen:         {tam_eslesme}")
print(f"Bulanik eslesen:     {bulanik_eslesme}")
print(f"Global-tekil eslesen: {global_eslesme}")
print(f"Eslesmeyen:          {eslesmedi}")
print(f"Toplam basari orani: {(tam_eslesme + bulanik_eslesme + global_eslesme) / len(csv_rows):.1%}")

if eslesmedi:
    print("\nEslesmeyen ornekler (ilk 10):")
    sayac = 0
    for row, feat, yontem in eslesme_sonucu:
        if feat is None:
            print(f"  {row['ilce_adi']} / {row['mahalle_adi']}")
            sayac += 1
            if sayac >= 10:
                break

# -----------------------------------------------------------------
# 4) HER MAHALLE ICIN RISK SKORU HESAPLA (ILCE ICINDE GORECELI)
# -----------------------------------------------------------------
def ham_risk(row):
    return (
        int(row["cok_agir_hasarli_bina_sayisi"]) * 4
        + int(row["agir_hasarli_bina_sayisi"]) * 3
        + int(row["orta_hasarli_bina_sayisi"]) * 1
        + int(row["can_kaybi_sayisi"]) * 5
    )

ilce_gruplari = defaultdict(list)
for row, feat, yontem in eslesme_sonucu:
    ilce_gruplari[row["ilce_adi"]].append((row, feat, yontem))

temiz_kayitlar = []  # cikti CSV'si icin
for ilce, kayitlar in ilce_gruplari.items():
    hamlar = [ham_risk(r) for r, f, y in kayitlar]
    mn, mx = min(hamlar), max(hamlar)
    for (row, feat, yontem), ham in zip(kayitlar, hamlar):
        risk_ilce_gore = (ham - mn) / (mx - mn) if mx > mn else 0.0
        if feat is not None:
            disp = feat["properties"].get("display_name", "")
            temiz_mahalle = disp.split(",")[0].replace(" Mahallesi", "").strip()
            addr = feat["properties"].get("address", {})
            temiz_ilce = None
            for alan in ("town", "suburb", "city_district", "county", "village"):
                deger = addr.get(alan)
                if deger and deger.strip() != temiz_mahalle and "Mahalle" not in deger:
                    temiz_ilce = deger
                    break
            temiz_ilce = temiz_ilce or row["ilce_adi"].title()
        else:
            temiz_mahalle = row["mahalle_adi"].title()
            temiz_ilce = row["ilce_adi"].title()
        temiz_kayitlar.append({
            "ilce": row["ilce_adi"],
            "mahalle": row["mahalle_adi"],
            "temiz_ilce_adi": temiz_ilce,
            "temiz_mahalle_adi": temiz_mahalle,
            "uavt": row["mahalle_koy_uavt"],
            "ham_risk_skoru": ham,
            "ilce_ici_goreceli_risk": round(risk_ilce_gore, 4),
            "can_kaybi_tahmini": row["can_kaybi_sayisi"],
            "cok_agir_hasarli_bina": row["cok_agir_hasarli_bina_sayisi"],
            "poligon_eslesme": yontem,
            "poligon_var_mi": feat is not None,
        })

# -----------------------------------------------------------------
# 5) TEMIZ VERIYI CSV OLARAK KAYDET
# -----------------------------------------------------------------
cikti_yolu = "istanbul_mahalle_risk_skorlari.csv"
with open(cikti_yolu, "w", encoding="utf-8", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=list(temiz_kayitlar[0].keys()))
    writer.writeheader()
    writer.writerows(temiz_kayitlar)
print(f"\nTemizlenmis risk verisi kaydedildi: {cikti_yolu}")

# -----------------------------------------------------------------
# 6) ISTANBUL GENELINDE EN RISKLI 15 MAHALLE (can kaybi tahminine gore)
# -----------------------------------------------------------------
en_riskli = sorted(temiz_kayitlar, key=lambda r: -int(r["can_kaybi_tahmini"]))[:15]
print("\n=== ISTANBUL GENELINDE CAN KAYBI TAHMININE GORE EN RISKLI 15 MAHALLE ===")
for r in en_riskli:
    print(f"  {r['ilce']:15s} / {r['mahalle']:20s} -> tahmini can kaybi: {r['can_kaybi_tahmini']}")

# -----------------------------------------------------------------
# 7) GENEL AMACLI FONKSIYON: HERHANGI BIR ILCE ICIN RISK GRAFI KUR
# -----------------------------------------------------------------
def build_district_risk_graph(ilce_adi_csv, rows=14, cols=14):
    """Verilen ilce icin: mahalle risk skorlarini gercek poligonlarla
    birlestirip, o ilcenin sinirlari icinde sentetik bir yol agi kurar ve
    her kenara risk agirligi atar. Gercek OSM verisiyle calisirken TEK
    degisecek olan sey bu sentetik grid yerine ox.graph_from_place() olacak;
    risk atama ve agirliklandirma mantigi ayni kalir.

    Return: (G, polygons_dict, risk_dict, bounds)
    """
    kayitlar = ilce_gruplari.get(ilce_adi_csv)
    if not kayitlar:
        raise ValueError(f"'{ilce_adi_csv}' CSV'de bulunamadi. "
                          f"Mevcut ilceler: {sorted(ilce_gruplari.keys())}")

    polygons = {}
    risk_map = {}
    hamlar = [ham_risk(r) for r, f, y in kayitlar]
    mn, mx = min(hamlar), max(hamlar)
    for (row, feat, yontem), ham in zip(kayitlar, hamlar):
        if feat is None:
            continue
        ad = row["mahalle_adi"]
        polygons[ad] = shape(feat["geometry"])
        risk_map[ad] = (ham - mn) / (mx - mn) if mx > mn else 0.0

    if not polygons:
        raise ValueError(f"'{ilce_adi_csv}' icin hicbir mahallenin poligonu bulunamadi.")

    all_bounds = [p.bounds for p in polygons.values()]
    min_lon = min(b[0] for b in all_bounds)
    min_lat = min(b[1] for b in all_bounds)
    max_lon = max(b[2] for b in all_bounds)
    max_lat = max(b[3] for b in all_bounds)

    G = nx.Graph()
    node_id = lambda r, c: r * cols + c
    for r in range(rows):
        for c in range(cols):
            lat = min_lat + (max_lat - min_lat) * r / (rows - 1)
            lon = min_lon + (max_lon - min_lon) * c / (cols - 1)
            G.add_node(node_id(r, c), y=lat, x=lon)
    for r in range(rows):
        for c in range(cols):
            if c < cols - 1:
                G.add_edge(node_id(r, c), node_id(r, c + 1))
            if r < rows - 1:
                G.add_edge(node_id(r, c), node_id(r + 1, c))

    def mahalle_bul(lat, lon):
        pt = Point(lon, lat)
        for ad, poly in polygons.items():
            if poly.contains(pt):
                return ad
        return None

    for u, v in G.edges():
        y1, x1 = G.nodes[u]["y"], G.nodes[u]["x"]
        y2, x2 = G.nodes[v]["y"], G.nodes[v]["x"]
        orta_lat, orta_lon = (y1 + y2) / 2, (x1 + x2) / 2
        mahalle = mahalle_bul(orta_lat, orta_lon)
        risk = risk_map.get(mahalle, 0.3)
        length = ((y1 - y2) ** 2 + (x1 - x2) ** 2) ** 0.5 * 111000
        G.edges[u, v]["length"] = length
        G.edges[u, v]["mahalle"] = mahalle
        G.edges[u, v]["risk"] = risk
        G.edges[u, v]["risk_weight"] = length * (1 + 3 * risk)

    bounds = (min_lat, min_lon, max_lat, max_lon)
    return G, polygons, risk_map, bounds


def rotalari_haritaya_ciz(ilce_adi_csv, dosya_adi=None, rows=14, cols=14):
    """build_district_risk_graph'i kullanarak en kisa ve en guvenli rotayi
    hesaplar, gercek mahalle sinirlariyla birlikte foliuma cizer."""
    G, polygons, risk_map, (min_lat, min_lon, max_lat, max_lon) = \
        build_district_risk_graph(ilce_adi_csv, rows, cols)

    node_id = lambda r, c: r * cols + c
    orig = node_id(0, 0)
    dest = node_id(rows - 1, cols - 1)

    route_short = nx.shortest_path(G, orig, dest, weight="length")
    route_safe = nx.shortest_path(G, orig, dest, weight="risk_weight")

    def renk(risk):
        if risk > 0.66:
            return "#c0392b"
        elif risk > 0.33:
            return "#e67e22"
        return "#27ae60"

    m = folium.Map(location=[(min_lat + max_lat) / 2, (min_lon + max_lon) / 2],
                    zoom_start=13, tiles="CartoDB positron")

    for ad, poly in polygons.items():
        risk = risk_map.get(ad, 0)
        geojson_data = {
            "type": "Feature",
            "properties": {"name": ad, "risk": round(risk, 2)},
            "geometry": poly.__geo_interface__,
        }
        folium.GeoJson(
            geojson_data,
            style_function=lambda feat, r=risk: {
                "fillColor": renk(r), "color": "#555", "weight": 1, "fillOpacity": 0.35
            },
            tooltip=f"{ad} (risk: {risk:.2f})",
        ).add_to(m)

    def rotayi_ciz(route, color, label):
        coords = [(G.nodes[n]["y"], G.nodes[n]["x"]) for n in route]
        folium.PolyLine(coords, color=color, weight=5, opacity=0.9, tooltip=label).add_to(m)

    rotayi_ciz(route_short, "blue", "En kisa rota")
    rotayi_ciz(route_safe, "purple", "En guvenli rota (gercek risk verisiyle)")

    folium.Marker([G.nodes[orig]["y"], G.nodes[orig]["x"]], tooltip="Kaynak",
                  icon=folium.Icon(color="black")).add_to(m)
    folium.Marker([G.nodes[dest]["y"], G.nodes[dest]["x"]], tooltip="Hedef",
                  icon=folium.Icon(color="darkred")).add_to(m)

    if dosya_adi is None:
        # Dosya adini ASCII-guvenli hale getir (Turkce karakterleri sadelestir)
        cevirim = str.maketrans("çğıöşü", "cgiosu")
        slug = ilce_adi_csv.lower().translate(cevirim)
        slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")
        dosya_adi = f"{slug}_risk_haritasi.html"
    m.save(dosya_adi)
    print(f"Harita kaydedildi: {dosya_adi}")
    return dosya_adi


# -----------------------------------------------------------------
# 8) TEST: FARKLI ILCELERLE PIPELINE'IN GENELLIGINI DOGRULA
# -----------------------------------------------------------------
if __name__ == "__main__":
    test_ilceleri = ["KADIK\u00d6Y", "\u00dcSK\u00dcDAR", "BE\u015e\u0130KTA\u015e"]
    # NOT: CSV'deki gercek (bozuk) ilce adlarini kullaniyoruz -- asagida
    # gercek karsiliklarini otomatik buluyoruz.
    mevcut_ilceler = sorted(ilce_gruplari.keys())
    print(f"\nCSV'deki ilce adlari (bozuk halleriyle) - ilk 5: {mevcut_ilceler[:5]}")

    for hedef in ["KADIK", "SK", "BE"]:  # kismi eslesme ile bul
        eslesenler = [i for i in mevcut_ilceler if hedef in i]
        if eslesenler:
            ilce = eslesenler[0]
            print(f"\n--- {ilce} icin risk grafi + rota kuruluyor ---")
            try:
                rotalari_haritaya_ciz(ilce)
            except Exception as e:
                print(f"HATA ({ilce}): {e}")
