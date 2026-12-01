# -*- coding: utf-8 -*-
"""
00 - TUM HAM VERIYI SIFIRDAN INDIR

Bu script projenin ihtiyac duydugu butun ham veriyi kaynaklarindan
yeniden indirir ve data/raw/ altina yazar. Hicbir analiz yapmaz.

Indirilenler:
  1. IBB Deprem Senaryosu Analiz Sonuclari (CKAN API uzerinden en guncel URL)
     -> Orijinal dosya Windows-1254 (cp1254) kodlamali. Hem orijinal baytlari
        hem de dogru cozulmus UTF-8 kopyasini sakliyoruz. (Eski surumde
        "bozuk karakter" sanilan sey aslinda yanlis kodlamayla okumaktan
        kaynaklaniyordu.)
  2. OSM'den Istanbul ilce (admin_level=6) ve mahalle (admin_level=8) sinirlari
     -> Her mahalleye, merkez noktasinin dustugu ilce atanir.
  3. Hedef ilce (varsayilan Kadikoy) icin OSM arac yol agi (+ cevresinde tampon)
     -> genislik, serit, kopru, tunel etiketleriyle birlikte .graphml
  4. Hedef ilce icin OSM tesisleri: hastane, itfaiye, polis, toplanma alani

Kullanim:
    python src/00_veri_indir.py                 # Kadikoy
    python src/00_veri_indir.py --ilce Uskudar  # baska bir ilce
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import osmnx as ox
import requests

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
OSM_DIR = RAW / "osm"

IBB_PAKET_API = ("https://data.ibb.gov.tr/api/3/action/package_show"
                 "?id=deprem-senaryosu-analiz-sonuclari")

# Yol kenarlarinda saklanacak ek OSM etiketleri (enkaz / kopru riski icin)
EK_YOL_ETIKETLERI = ["width", "lanes", "bridge", "tunnel", "layer",
                     "surface", "oneway", "maxspeed", "highway", "name"]

TESIS_ETIKETLERI = {
    "hastane":         {"amenity": "hospital"},
    "itfaiye":         {"amenity": "fire_station"},
    "polis":           {"amenity": "police"},
    "toplanma_alani":  {"emergency": "assembly_point"},
}

# Ilce sinirinin ne kadar disindaki yollar da indirilsin? Komsu ilcelerdeki
# itfaiye istasyonlari (00b'de 4 km) ve hastaneler (2 km) ag icinde kalsin
# diye 4.5 km. Daha kucuk bir deger daha hizli ama komsu tesisleri disarida birakir.
TAMPON_METRE = 4500


OVERPASS_SUNUCULARI = [
    "https://overpass-api.de/api",
    "https://overpass.private.coffee/api",
    "https://maps.mail.ru/osm/tools/overpass/api",
]


def log(msg):
    print(msg, flush=True)


def http_getir(url, deneme=5):
    """Basit HTTP GET; baglanti koparsa artan beklemeyle yeniden dener."""
    for i in range(deneme):
        try:
            r = requests.get(url, timeout=120)
            r.raise_for_status()
            return r
        except requests.exceptions.RequestException as e:
            if i == deneme - 1:
                raise
            log(f"   ! {url[:60]}... hata ({type(e).__name__}), "
                f"{10 * (i + 1)} sn sonra tekrar...")
            time.sleep(10 * (i + 1))


def dayanikli(fn, *args, deneme=6, **kwargs):
    """Overpass yogunken (429/502/504) bekleyip yeniden dener; her denemede
    siradaki yedek sunucuya gecer."""
    bekle = 15
    for i in range(deneme):
        ox.settings.overpass_url = OVERPASS_SUNUCULARI[i % len(OVERPASS_SUNUCULARI)]
        try:
            return fn(*args, **kwargs)
        except (ox._errors.ResponseStatusCodeError,
                requests.exceptions.RequestException) as e:
            if i == deneme - 1:
                raise
            log(f"   ! {ox.settings.overpass_url} yanit vermedi "
                f"({str(e).splitlines()[0][:80]}), {bekle} sn sonra tekrar...")
            time.sleep(bekle)
            bekle = min(bekle * 2, 120)


# -----------------------------------------------------------------
# 1) IBB DEPREM SENARYOSU
# -----------------------------------------------------------------
def ibb_indir(meta):
    log("1/4 - IBB deprem senaryosu indiriliyor...")
    paket = http_getir(IBB_PAKET_API).json()["result"]
    kaynak = next(r for r in paket["resources"] if r["format"].upper() == "CSV")
    url = kaynak["url"]
    ham = http_getir(url).content

    orijinal = RAW / "ibb_deprem_senaryosu_orijinal_cp1254.csv"
    orijinal.write_bytes(ham)

    metin = ham.decode("cp1254")
    temiz = RAW / "ibb_deprem_senaryosu.csv"
    temiz.write_text(metin, encoding="utf-8", newline="")

    satir = len(metin.strip().splitlines()) - 1
    ilceler = {l.split(";")[0] for l in metin.strip().splitlines()[1:]}
    log(f"   {satir} mahalle satiri, {len(ilceler)} ilce -> {temiz.name}")
    meta["ibb"] = {"url": url, "kaynak_son_guncelleme": kaynak.get("last_modified"),
                   "satir": satir, "ilce": len(ilceler), "kodlama": "cp1254 -> utf-8"}


# -----------------------------------------------------------------
# 2) OSM ILCE + MAHALLE SINIRLARI (TUM ISTANBUL)
# -----------------------------------------------------------------
def sinirlar_indir(meta):
    log("2/4 - OSM ilce ve mahalle sinirlari indiriliyor (Istanbul geneli)...")
    istanbul = dayanikli(ox.geocode_to_gdf, "İstanbul, Türkiye")
    sinir = dayanikli(
        ox.features_from_polygon, istanbul.geometry.iloc[0],
        tags={"boundary": "administrative", "admin_level": ["6", "8"]},
    )
    sinir = sinir[sinir.geometry.type.isin(["Polygon", "MultiPolygon"])].reset_index()
    sinir = sinir[sinir["boundary"] == "administrative"]

    ilce = sinir[sinir["admin_level"] == "6"][["id", "name", "geometry"]].copy()
    ilce = ilce[ilce.geometry.representative_point().within(istanbul.geometry.iloc[0])]
    ilce = ilce.rename(columns={"id": "osm_id", "name": "ilce"})

    mah = sinir[sinir["admin_level"] == "8"][["id", "name", "geometry"]].copy()
    mah = mah.rename(columns={"id": "osm_id", "name": "mahalle_osm"})
    mah["mahalle"] = (mah["mahalle_osm"].str.replace(r"\s+Mahallesi$", "", regex=True)
                      .str.strip())

    # Her mahalleyi, icinde kalan bir noktasina gore ilcesine ata
    noktalar = mah.copy()
    noktalar["geometry"] = mah.geometry.representative_point()
    eslesen = gpd.sjoin(noktalar, ilce[["ilce", "geometry"]], how="left",
                        predicate="within")
    mah["ilce"] = eslesen["ilce"].values
    mah = mah[mah["ilce"].notna()]

    ilce.to_file(OSM_DIR / "istanbul_ilceler.geojson", driver="GeoJSON")
    mah.to_file(OSM_DIR / "istanbul_mahalleler.geojson", driver="GeoJSON")
    log(f"   {len(ilce)} ilce, {len(mah)} mahalle poligonu kaydedildi.")
    meta["osm_sinirlar"] = {"ilce": len(ilce), "mahalle": len(mah)}
    return ilce


# -----------------------------------------------------------------
# 3) HEDEF ILCE YOL AGI
# -----------------------------------------------------------------
def tamponlu_alan(ilce_gdf, ilce_adi, tampon):
    secim = ilce_gdf[ilce_gdf["ilce"].str.casefold() == ilce_adi.casefold()]
    if secim.empty:
        raise SystemExit(f"'{ilce_adi}' OSM ilce listesinde yok. "
                         f"Mevcut: {sorted(ilce_gdf['ilce'].dropna())}")
    alan = secim.to_crs(32635).buffer(tampon).to_crs(4326).iloc[0]
    return secim.iloc[0]["ilce"], alan


def yol_agi_indir(alan, slug, meta, tampon):
    log(f"3/4 - OSM arac yol agi indiriliyor (tampon {tampon} m, birkac dakika "
        f"surebilir)...")
    ox.settings.useful_tags_way = list(set(ox.settings.useful_tags_way)
                                       | set(EK_YOL_ETIKETLERI))
    G = dayanikli(ox.graph_from_polygon, alan, network_type="drive", simplify=True)
    yol = OSM_DIR / f"{slug}_yol_agi.graphml"
    ox.save_graphml(G, yol)
    log(f"   {len(G.nodes)} dugum, {len(G.edges)} kenar -> {yol.name}")
    meta["yol_agi"] = {"dugum": len(G.nodes), "kenar": len(G.edges),
                       "tampon_m": tampon}


# -----------------------------------------------------------------
# 4) TESISLER (hastane, itfaiye, polis, toplanma alani)
# -----------------------------------------------------------------
def tesisler_indir(alan, slug, meta):
    log("4/4 - OSM tesisleri indiriliyor...")
    parcalar = []
    for tur, etiket in TESIS_ETIKETLERI.items():
        try:
            f = dayanikli(ox.features_from_polygon, alan, tags=etiket)
        except ox._errors.InsufficientResponseError:
            f = gpd.GeoDataFrame(geometry=[], crs=4326)
        if f.empty:
            log(f"   {tur:15s}: 0")
            continue
        f = f.reset_index()
        f["tur"] = tur
        # Poligon tesisleri (hastane binasi vb.) tek noktaya indir
        f["geometry"] = f.to_crs(32635).geometry.representative_point().to_crs(4326)
        kolonlar = [k for k in ["element", "id", "name", "tur", "emergency",
                                "healthcare", "operator", "geometry"] if k in f]
        parcalar.append(f[kolonlar])
        log(f"   {tur:15s}: {len(f)}")
        meta.setdefault("tesisler", {})[tur] = len(f)

    tesis = gpd.GeoDataFrame(
        __import__("pandas").concat(parcalar, ignore_index=True), crs=4326)
    tesis.to_file(OSM_DIR / f"{slug}_tesisler.geojson", driver="GeoJSON")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ilce", default="Kadıköy")
    ap.add_argument("--tampon", type=int, default=TAMPON_METRE,
                    help="ilce sinirinin disina tasan yol agi genisligi (m)")
    ap.add_argument("--sadece-yol", action="store_true",
                    help="IBB senaryosu ve Istanbul sinirlarini yeniden indirme; "
                         "mevcutlari kullanip yalnizca yol agi + tesisleri indir")
    args = ap.parse_args()

    OSM_DIR.mkdir(parents=True, exist_ok=True)
    ox.settings.log_console = False
    ox.settings.requests_timeout = 300
    # Istanbul sinir sorgusunu parcalara bolmesin (tek istek = daha az yuk)
    ox.settings.max_query_area_size = 50_000_000_000

    meta_yolu = RAW / "indirme_bilgisi.json"
    meta = json.loads(meta_yolu.read_text(encoding="utf-8")) \
        if args.sadece_yol and meta_yolu.exists() else {}
    meta.update({"indirme_zamani": datetime.now(timezone.utc).isoformat(
        timespec="seconds"), "hedef_ilce": args.ilce})
    if args.sadece_yol:
        log("1-2/4 - Atlandi (--sadece-yol): mevcut IBB ve sinir dosyalari kullaniliyor")
        ilce_gdf = gpd.read_file(OSM_DIR / "istanbul_ilceler.geojson")
    else:
        ibb_indir(meta)
        ilce_gdf = sinirlar_indir(meta)
    ilce_adi, alan = tamponlu_alan(ilce_gdf, args.ilce, args.tampon)
    slug = ilce_adi.casefold().translate(str.maketrans("çğıöşüi̇", "cgiosui "))
    slug = "".join(c for c in slug if c.isalnum())
    yol_agi_indir(alan, slug, meta, args.tampon)
    tesisler_indir(alan, slug, meta)

    meta_yolu.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    log("\nTAMAMLANDI. Ozet: data/raw/indirme_bilgisi.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
