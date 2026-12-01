# -*- coding: utf-8 -*-
"""
01 - MAHALLE RISK SKORLAMA (tum Istanbul)

Girdiler (00_veri_indir.py ve 00b_tesis_ve_toplanma_hazirla.py indirir):
  data/raw/ibb_deprem_senaryosu.csv            IBB 7.5 Mw senaryosu (UTF-8)
  data/raw/ibb/mahalle_bina_sayilari_2017.csv  IBB bina stoku (yas, kat)
  data/raw/osm/istanbul_mahalleler.geojson     OSM mahalle sinirlari

Eski surume (src/eski/01_veri_isleme_ve_risk_skorlama.py) gore farklar:
  * Turkce karakterler dogru kodlamayla (cp1254) okundugu icin "?" iskeleti
    ile bulanik eslestirmeye gerek kalmadi; mahalle-poligon eslesmesi isimle
    birebir yapiliyor (Telsiz->Bestelsiz, Erenkoy->Merdivenkoy hatalari yok).
  * Bina stoku UAVT koduyla birlestirildi: hasar MUTLAK sayi degil ORAN olarak
    olculuyor (buyuk mahalle sirf buyuk oldugu icin riskli gorunmuyor).
  * Skor ILCE ICINDE min-max degil, ISTANBUL GENELINDE yuzdelik sira: ilcenin
    en az riskli mahallesi otomatik olarak 0 almiyor, ilceler karsilastirilabilir.
  * Mahalle alani (km2) ile yogunluk hesaplaniyor.

Bilesenler (her biri Istanbul genelinde 0-1 yuzdelik siraya cevrilir):
  bina      : (cok agir + agir hasarli bina) / toplam bina
  insan     : (can kaybi + agir yarali) / km2
  altyapi   : (dogalgaz + icme suyu + atik su boru hasari) / km2
              -> zemin deformasyonu icin dolayli gosterge (sivilasma verisi
                 indirilebilir olmadigi icin)
  risk_skoru = 0.45*bina + 0.35*insan + 0.20*altyapi

Ayrica rota modeli icin bina basina YOLA YIKILMA olasiligi uretilir:
  bina_yikilma_olasiligi = (cok_agir*1.0 + agir*0.5) / toplam bina

Ciktilar:
  data/processed/istanbul_mahalle_risk.geojson
  data/processed/istanbul_mahalle_risk.csv
"""

import difflib
import re
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
OUT = PROJE / "data" / "processed"
UTM = 32635

AGIRLIKLAR = {"bina": 0.45, "insan": 0.35, "altyapi": 0.20}

# IBB senaryo verisi 2020 oncesi ilce adlarini kullaniyor
ILCE_ALIAS = {"eyup": "eyupsultan"}
BULANIK_ESIK = 0.85


def sade(s) -> str:
    s = str(s).replace("I", "ı").replace("İ", "i").lower()
    s = s.translate(str.maketrans("çğıöşüâî", "cgiosuai"))
    return re.sub(r"[^a-z0-9]", "", s)


def log(msg):
    print(msg, flush=True)


def veriyi_yukle():
    senaryo = pd.read_csv(RAW / "ibb_deprem_senaryosu.csv", sep=";", encoding="utf-8")
    bina = pd.read_csv(RAW / "ibb" / "mahalle_bina_sayilari_2017.csv", sep=";",
                       encoding="cp1254").drop(columns=["ilce_adi", "mahalle_adi"])
    df = senaryo.merge(bina, left_on="mahalle_koy_uavt", right_on="mahalle_uavt",
                       how="left", validate="one_to_one")
    eksik = df["1980_oncesi"].isna().sum()
    log(f"   {len(df)} mahalle, bina stoku UAVT ile eslesmeyen: {eksik}")
    df["toplam_bina"] = df[["1980_oncesi", "1980-2000_arasi", "2000_sonrasi"]].sum(axis=1)
    return df.drop(columns=["mahalle_uavt"])


def poligonlarla_eslestir(df):
    mah = gpd.read_file(RAW / "osm" / "istanbul_mahalleler.geojson")
    mah["ilce_k"] = mah["ilce"].map(sade)
    mah["mah_k"] = mah["mahalle"].map(sade)
    df["ilce_k"] = df["ilce_adi"].map(sade).replace(ILCE_ALIAS)
    df["mah_k"] = df["mahalle_adi"].map(sade)

    indeks = {(i, m): n for n, (i, m) in enumerate(zip(mah["ilce_k"], mah["mah_k"]))}
    eslesen, yontem = [], []
    for i, m in zip(df["ilce_k"], df["mah_k"]):
        if (i, m) in indeks:
            eslesen.append(indeks[(i, m)]); yontem.append("tam")
            continue
        # Ayni ilce icinde bulanik eslestirme ("MIMAR SINAN MERKEZ" -> "Mimar Sinan")
        adaylar = mah.index[mah["ilce_k"] == i]
        skorlar = [(difflib.SequenceMatcher(None, m, mah.at[j, "mah_k"]).ratio(), j)
                   for j in adaylar]
        skor, j = max(skorlar, default=(0, None))
        kapsar = j is not None and (m.startswith(mah.at[j, "mah_k"])
                                    or mah.at[j, "mah_k"].startswith(m))
        if j is not None and (skor >= BULANIK_ESIK or kapsar):
            eslesen.append(j); yontem.append(f"bulanik({skor:.2f})")
        else:
            eslesen.append(None); yontem.append("yok")
    df["poligon_eslesme"] = yontem
    df["_j"] = eslesen

    # Ayni poligona iki satir eslesmesin (eski surumdeki Telsiz->Bestelsiz hatasi)
    tekrar = df["_j"].notna() & df["_j"].duplicated(keep=False)
    if tekrar.any():
        log("   ! Ayni poligona birden cok mahalle eslesti, bulanik olanlar iptal:")
        for _, r in df[tekrar].iterrows():
            log(f"     {r['ilce_adi']} / {r['mahalle_adi']} ({r['poligon_eslesme']})")
        iptal = tekrar & (df["poligon_eslesme"] != "tam")
        df.loc[iptal, ["_j", "poligon_eslesme"]] = [None, "yok(cakisma)"]

    geom = [mah.at[int(j), "geometry"] if pd.notna(j) else None for j in df["_j"]]
    df["ilce"] = [mah.at[int(j), "ilce"] if pd.notna(j) else r.title()
                  for j, r in zip(df["_j"], df["ilce_adi"])]
    df["mahalle"] = [mah.at[int(j), "mahalle"] if pd.notna(j) else r.title()
                     for j, r in zip(df["_j"], df["mahalle_adi"])]
    gdf = gpd.GeoDataFrame(df.drop(columns=["_j", "ilce_k", "mah_k"]), geometry=geom,
                           crs=4326)
    sayim = gdf["poligon_eslesme"].str.extract(r"^(\w+)")[0].value_counts().to_dict()
    log(f"   Poligon eslesmesi: {sayim}")
    return gdf


def skorla(gdf):
    alan = gdf.to_crs(UTM).area / 1e6
    gdf["alan_km2"] = alan.where(gdf.geometry.notna()).round(3)

    gdf["agir_hasar_orani"] = ((gdf["cok_agir_hasarli_bina_sayisi"]
                                + gdf["agir_hasarli_bina_sayisi"]) / gdf["toplam_bina"])
    gdf["bina_yikilma_olasiligi"] = ((gdf["cok_agir_hasarli_bina_sayisi"] * 1.0
                                      + gdf["agir_hasarli_bina_sayisi"] * 0.5)
                                     / gdf["toplam_bina"])
    gdf["eski_bina_orani"] = gdf["1980_oncesi"] / gdf["toplam_bina"]
    gdf["insan_kaybi_km2"] = ((gdf["can_kaybi_sayisi"] + gdf["agir_yarali_sayisi"])
                              / gdf["alan_km2"])
    gdf["boru_hasari_km2"] = ((gdf["dogalgaz_boru_hasari"] + gdf["icme_suyu_boru_hasari"]
                               + gdf["atik_su_boru_hasari"]) / gdf["alan_km2"])

    # Istanbul geneli yuzdelik sira (0 = en dusuk, 1 = en yuksek)
    gdf["bilesen_bina"] = gdf["agir_hasar_orani"].rank(pct=True)
    gdf["bilesen_insan"] = gdf["insan_kaybi_km2"].rank(pct=True)
    gdf["bilesen_altyapi"] = gdf["boru_hasari_km2"].rank(pct=True)
    gdf["risk_skoru"] = sum(w * gdf[f"bilesen_{k}"] for k, w in AGIRLIKLAR.items())
    gdf["risk_sirasi_istanbul"] = gdf["risk_skoru"].rank(ascending=False, method="min")
    gdf["risk_sirasi_ilce"] = gdf.groupby("ilce")["risk_skoru"].rank(ascending=False,
                                                                       method="min")
    yuvarla = {"agir_hasar_orani": 4, "bina_yikilma_olasiligi": 4, "eski_bina_orani": 3,
               "insan_kaybi_km2": 2, "boru_hasari_km2": 2, "bilesen_bina": 3,
               "bilesen_insan": 3, "bilesen_altyapi": 3, "risk_skoru": 3}
    return gdf.round(yuvarla)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    log("1/3 - Senaryo ve bina stoku birlestiriliyor...")
    df = veriyi_yukle()
    log("2/3 - OSM mahalle poligonlariyla eslestiriliyor...")
    gdf = poligonlarla_eslestir(df)
    log("3/3 - Risk skorlari hesaplaniyor...")
    gdf = skorla(gdf)

    gdf.to_file(OUT / "istanbul_mahalle_risk.geojson", driver="GeoJSON")
    gdf.drop(columns="geometry").to_csv(OUT / "istanbul_mahalle_risk.csv", index=False,
                                        encoding="utf-8-sig")
    log(f"   Kaydedildi: istanbul_mahalle_risk.geojson / .csv")

    ilce = gdf.groupby("ilce").agg(risk=("risk_skoru", "mean"),
                                   can_kaybi=("can_kaybi_sayisi", "sum")).sort_values(
        "risk", ascending=False)
    log("\n   Ortalama risk skoruna gore ilk 10 ilce:")
    for ad, r in ilce.head(10).iterrows():
        log(f"     {ad:15s} risk={r['risk']:.3f}  can kaybi={int(r['can_kaybi'])}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
