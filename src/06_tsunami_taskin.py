# -*- coding: utf-8 -*-
"""
06 - KADIKOY TSUNAMI TASKIN ALANI (IBB'ye kalibre edilmis kuvet yaklasimi)

Kaynak: IBB & ODTU, "Kadikoy Ilcesi Tsunami Risk Analizi ve Eylem Plani
Raporu" (Haziran 2020). Rapordaki taskin haritalari yalnizca resim; mahalle
bazinda su basma alani / ortalama / maksimum derinlik tablolari var
(data/raw/ibb/kadikoy_tsunami_mahalle.csv, rapordan elle aktarildi).

Yontem (her senaryo icin: PIN, LSBC, LSY):
  1. Copernicus GLO-30 yukseklik modeli (30 m, DSM) + OSM mahalle sinirlari.
     Herhangi bir kara poligonunun disindaki piksel = deniz.
  2. "Dolum seviyesi": her kara pikseli icin, denizden o piksele giden yolda
     asilmasi gereken en yuksek kot (oncelikli taskin / priority-flood).
     Su seviyesi h iken taskina ugrayan pikseller = dolum_seviyesi <= h.
  3. Her etkilenen mahalle icin h, taskin alani IBB'nin verdigi su basma
     alanina ESIT olacak sekilde secilir. Derinlik = h - kot.
  4. Kalibrasyon kontrolu: modelin ortalama/maksimum derinligi rapordakiyle
     karsilastirilir.

Sinirlamalar: dalga dinamigi yok (kuvet modeli); DSM bina ve agac
yuksekliklerini icerdigi icin taskin sokaklara dogru kayar; yalnizca
Kadikoy'un 8 mahallesi icin kalibrasyon verisi var (komsu ilce kiyilari
taskinsiz kabul edilir).

Ciktilar (data/processed/tsunami/):
  kadikoy_tsunami_derinlik_{SEN}.tif   su derinligi (m), taskinsiz = 0
  kadikoy_tsunami_alani_{SEN}.geojson  taskin alani poligonu
  kalibrasyon.csv                      model vs IBB (alan, ort/maks derinlik)
  maruziyet.csv                        istasyon, hastane, toplanma alani,
                                       iskele, yol (km) - senaryo bazinda
"""

import heapq
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parametreler import P  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
PROC = PROJE / "data" / "processed"
CIKTI = PROC / "tsunami"
DEM = RAW / "dem" / "kadikoy_copernicus_dem30.tif"
# Kadikoy 41.0 enlemini kestigi icin iki pafta gerekiyor (N40 ve N41)
DEM_URLLER = [("/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com/"
               f"Copernicus_DSM_COG_10_{p}_00_E029_00_DEM/"
               f"Copernicus_DSM_COG_10_{p}_00_E029_00_DEM.tif") for p in ("N40", "N41")]
TABLO = RAW / "ibb" / "kadikoy_tsunami_mahalle.csv"
ILCE = "Kadıköy"
UTM = 32635
SENARYOLAR = ["PIN", "LSBC", "LSY"]
SENARYO_ACIKLAMA = {"PIN": "Prens Adaları Fayı (sismik)",
                    "LSBC": "Büyükçekmece açıkları denizaltı heyelanı",
                    "LSY": "Yenikapı açıkları denizaltı heyelanı"}

# Tsunami kirilganlik varsayimlari (log-normal: medyan derinlik, beta).
# Kalibre edilmedi; Turkiye'ye ozgu veri yok. Yol: arac, enkaz, molozla
# gecilemez hale gelme. Iskele: yanasma/bosaltma icin kullanilamaz hale gelme.
YOL_MEDYAN_M, YOL_BETA = P("TSUNAMI_YOL_MEDYAN_M"), 0.5
ISKELE_MEDYAN_M, ISKELE_BETA = P("TSUNAMI_ISKELE_MEDYAN_M"), 0.6
ISKELE_YARICAP_M = 150   # iskelenin kara tarafinda bakilacak alan

# Bina tsunami kirilganligi (log-normal; medyan su derinligi, m).
# Bicim Suppasri vd. (2013, Nat Hazards 66:319-341; 2011 Tohoku verisi) ile
# uyumlu: betonarme ve 2 kattan yuksek binalar belirgin sekilde daha dayanikli.
# SAYISAL DEGERLER KAYNAKTAN ALINMADI (makale degerleri yalnizca grafik olarak
# erisilebildi) -> Kadikoy'un agirlikli olarak 5-9 katli betonarme stoku icin
# VARSAYIM. Belirsizligi gostermek icin uc duzey:
#   "yikilma"  : cok agir hasar esdegeri (kurtarma onceligi 1)
#   "agir"     : agir hasar ve ustu (yikilmayanlarin AGIR_PAYI'si kurtarma ister)
BINA_KIRILGANLIK = {
    "dusuk":  {"yikilma": 9.0, "agir": 4.0},   # daha dayanikli stok
    "orta":   {"yikilma": 6.0, "agir": 2.5},
    "yuksek": {"yikilma": 4.0, "agir": 1.5},   # eski yigma agirlikli stok
}
BINA_BETA = 0.6
YAKIN_M = 50             # taskin sinirina bu kadar yakin tesisler de raporlanir
                         # (30 m'lik model cozunurlugunde sinir belirsiz)


def log(msg):
    print(msg, flush=True)


def lognormal_cdf(x, medyan, beta):
    from scipy.stats import norm
    x = np.asarray(x, float)
    with np.errstate(divide="ignore"):
        return np.where(x > 0, norm.cdf(np.log(np.maximum(x, 1e-9) / medyan) / beta), 0.0)


def yol_kapanma_olasiligi(derinlik):
    return lognormal_cdf(derinlik, YOL_MEDYAN_M, YOL_BETA)


def iskele_hasar_olasiligi(derinlik):
    return lognormal_cdf(derinlik, ISKELE_MEDYAN_M, ISKELE_BETA)


def derinlik_yolu(senaryo):
    return CIKTI / f"kadikoy_tsunami_derinlik_{senaryo}.tif"


def bina_hasar_olasiliklari(derinlik, duzey="orta"):
    """(P(yikilma), P(agir ve ustu)) - derinlige gore."""
    k = BINA_KIRILGANLIK[duzey]
    return (lognormal_cdf(derinlik, k["yikilma"], BINA_BETA),
            lognormal_cdf(derinlik, k["agir"], BINA_BETA))


def tsunami_bina_tablosu(senaryo):
    """IBB tablosundan: mahalle -> suyla temas eden bina sayisi (MK gruplari)."""
    t = pd.read_csv(TABLO)
    t = t[t["senaryo"] == senaryo]
    return dict(zip(t["mahalle"], t["etkilenen_bina_mk"]))


def mahalle_derinlikleri(senaryo):
    """Her etkilenen mahalle icin taskindaki piksellerin derinlik dizisi."""
    mah = gpd.read_file(RAW / "osm" / "istanbul_mahalleler.geojson")
    mah = mah[mah["ilce"] == ILCE]
    sonuc = {}
    with rasterio.open(derinlik_yolu(senaryo)) as src:
        d = src.read(1)
        for ad in tsunami_bina_tablosu(senaryo):
            g = mah.loc[mah["mahalle"] == ad, "geometry"]
            if g.empty:
                continue
            maske = features.rasterize(((x, 1) for x in g), out_shape=d.shape,
                                       transform=src.transform, fill=0).astype(bool)
            v = d[maske & (d > 0)]
            if v.size:
                sonuc[ad] = v
    return sonuc


def beklenen_bina_hasari(senaryo, duzey, deprem_agir_orani):
    """Mahalle bazinda beklenen tsunami bina hasari (deprem ile cift sayim
    duzeltmesi: deprem agir hasarli binalar dusulur)."""
    temas = tsunami_bina_tablosu(senaryo)
    satir = []
    for ad, dd in mahalle_derinlikleri(senaryo).items():
        pc, pm = bina_hasar_olasiliklari(dd, duzey)
        q = deprem_agir_orani.get(ad, 0.0)
        n = temas[ad]
        satir.append({"senaryo": senaryo, "kirilganlik": duzey, "mahalle": ad,
                      "suyla_temas_bina": n,
                      "ort_p_yikilma": round(float(pc.mean()), 4),
                      "ort_p_agir": round(float(pm.mean()), 4),
                      "beklenen_yikilma": round(float(n * pc.mean() * (1 - q)), 1),
                      "beklenen_agir_yikilmayan": round(float(
                          n * (pm - pc).mean() * (1 - q)), 1)})
    return pd.DataFrame(satir)


# -----------------------------------------------------------------
# 1) YUKSEKLIK MODELI
# -----------------------------------------------------------------
def dem_hazirla(mah):
    if DEM.exists():
        return
    from rasterio.merge import merge
    log("   Copernicus DEM (N40 + N41 paftalari) indiriliyor...")
    b = mah[mah["ilce"] == ILCE].total_bounds
    DEM.parent.mkdir(parents=True, exist_ok=True)
    kaynaklar = [rasterio.open(u) for u in DEM_URLLER]
    try:
        # merge pafta sinirlarini dogru birlestirir (tek paftadan pencere okumak,
        # pencere pafta disina tasinca goruntuyu kaydiriyordu)
        a, tr = merge(kaynaklar, bounds=(b[0] - 0.01, b[1] - 0.01, b[2] + 0.01,
                                         b[3] + 0.01))
        crs = kaynaklar[0].crs
    finally:
        for s in kaynaklar:
            s.close()
    prof = {"driver": "GTiff", "dtype": a.dtype, "count": 1, "crs": crs,
            "height": a.shape[1], "width": a.shape[2], "compress": "deflate",
            "transform": tr}
    with rasterio.open(DEM, "w", **prof) as dst:
        dst.write(a[0], 1)
    # Dogrulama: bilinen noktalar (Goztepe ~45 m, Erenkoy ~44 m, Moda ~34 m)
    with rasterio.open(DEM) as s:
        for ad, (x, y) in {"Göztepe": (29.060, 40.980), "Erenköy": (29.075, 40.972),
                           "Moda": (29.025, 40.982)}.items():
            log(f"   kontrol {ad}: {list(s.sample([(x, y)]))[0][0]:.1f} m")


# -----------------------------------------------------------------
# 2) DOLUM SEVIYESI (priority-flood)
# -----------------------------------------------------------------
def dolum_seviyesi(kot, deniz):
    """Her piksel icin denizden ulasmak icin gereken minimum su seviyesi."""
    h, w = kot.shape
    seviye = np.full(kot.shape, np.inf)
    yigin = []
    for r, c in zip(*np.nonzero(deniz)):
        seviye[r, c] = -np.inf
        heapq.heappush(yigin, (-np.inf, r, c))
    komsu = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    while yigin:
        s, r, c = heapq.heappop(yigin)
        if s > seviye[r, c]:
            continue
        for dr, dc in komsu:
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w:
                yeni = max(s, kot[rr, cc])
                if yeni < seviye[rr, cc]:
                    seviye[rr, cc] = yeni
                    heapq.heappush(yigin, (yeni, rr, cc))
    return seviye


# -----------------------------------------------------------------
# 3) KALIBRASYON
# -----------------------------------------------------------------
def kalibre_et(kot, seviye, mah_id, piksel_m2, tablo, idler):
    derinlik = np.zeros(kot.shape, np.float32)
    satirlar = []
    for _, r in tablo.iterrows():
        mid = idler.get(r["mahalle"])
        if mid is None:
            log(f"   ! {r['mahalle']} OSM'de yok, atlandi")
            continue
        maske = mah_id == mid
        sv = np.sort(seviye[maske])
        n_hedef = int(round(r["su_basma_alani_m2"] / piksel_m2))
        n_hedef = min(max(n_hedef, 1), len(sv))
        h = sv[n_hedef - 1]
        taskin = maske & (seviye <= h)
        d = np.clip(h - kot, 0, None) * taskin
        ham = d[taskin]
        # 2. asama: DSM bina yuksekliklerini icerdigi icin kuvet modeli derinligi
        # abartir; derinlikleri mahalledeki IBB ortalama derinligine olcekle
        olcek = r["ort_derinlik_m"] / ham.mean() if ham.size and ham.mean() > 0 else 1
        d = d * olcek
        derinlik = np.maximum(derinlik, d.astype(np.float32))
        dd = d[taskin]
        satirlar.append({
            "senaryo": r["senaryo"], "mahalle": r["mahalle"],
            "su_seviyesi_m": round(float(h), 2),
            "alan_ibb_m2": r["su_basma_alani_m2"],
            "alan_model_m2": round(float(taskin.sum() * piksel_m2)),
            "ham_ort_derinlik": round(float(ham.mean()), 2) if ham.size else 0,
            "derinlik_olcegi": round(float(olcek), 3),
            "ort_derinlik_ibb": r["ort_derinlik_m"],
            "ort_derinlik_model": round(float(dd.mean()), 2) if dd.size else 0,
            "max_derinlik_ibb": r["max_derinlik_m"],
            "max_derinlik_model": round(float(dd.max()), 2) if dd.size else 0})
    return derinlik, pd.DataFrame(satirlar)


# -----------------------------------------------------------------
# 4) MARUZIYET
# -----------------------------------------------------------------
def nokta_derinligi(gdf, yol_tif, yaricap_m=0):
    """Her noktada (yaricap > 0 ise cevresindeki en yuksek) su derinligi.
    Raster disindaki noktalar 0 (kalibrasyon verisi yok)."""
    with rasterio.open(yol_tif) as src:
        d = src.read(1)
        sonuc = []
        for p in gdf.to_crs(4326).geometry:
            r, c = src.index(p.x, p.y)
            if not (0 <= r < d.shape[0] and 0 <= c < d.shape[1]):
                sonuc.append(0.0)      # negatif indeks numpy'da sarar: atla
                continue
            n = max(int(np.ceil(yaricap_m / 25)), 0)
            r0, r1 = max(r - n, 0), min(r + n + 1, d.shape[0])
            c0, c1 = max(c - n, 0), min(c + n + 1, d.shape[1])
            pencere = d[r0:r1, c0:c1]
            sonuc.append(float(pencere.max()) if pencere.size else 0.0)
    return np.array(sonuc)


def taskina_mesafe(gdf, senaryo):
    """Noktanin taskin alanina uzakligi (m); icindeyse 0."""
    alan = gpd.read_file(CIKTI / f"kadikoy_tsunami_alani_{senaryo}.geojson").to_crs(UTM)
    return gdf.to_crs(UTM).distance(alan.union_all()).to_numpy()


def kenar_derinligi(kenar_gdf, yol_tif, aralik_m=15):
    """Her yol kenari boyunca (aralik_m'de bir) orneklenen EN YUKSEK derinlik."""
    ku = kenar_gdf.to_crs(UTM)
    noktalar, sahip = [], []
    for i, g in enumerate(ku.geometry):
        n = max(int(g.length // aralik_m), 1)
        for t in np.linspace(0, 1, n + 1):
            noktalar.append(g.interpolate(t, normalized=True))
            sahip.append(i)
    pts = gpd.GeoSeries(noktalar, crs=UTM).to_crs(4326)
    with rasterio.open(yol_tif) as src:
        d = np.array([v[0] for v in src.sample(zip(pts.x, pts.y))], float)
    d = np.nan_to_num(d)
    return pd.Series(d).groupby(np.array(sahip)).max().reindex(
        range(len(ku)), fill_value=0).to_numpy()


def maruziyet(senaryo):
    tif = derinlik_yolu(senaryo)
    satirlar = []
    # Tesis ve toplanma alanlari: noktadaki derinlik + taskin sinirina mesafe.
    # Taskinin icinde (mesafe 0) ya da YAKIN_M icindekiler raporlanir.
    tesis = gpd.read_file(PROC / "kadikoy_mudahale_tesisleri.geojson")
    tesis["derinlik"] = nokta_derinligi(tesis, tif, 0)
    tesis["mesafe"] = taskina_mesafe(tesis, senaryo)
    for _, r in tesis[(tesis["mesafe"] <= YAKIN_M) & tesis["tur"].isin(
            ["itfaiye", "hastane", "112_acil", "polis"])].iterrows():
        satirlar.append({"senaryo": senaryo, "tur": r["tur"], "ad": r["ad"],
                         "derinlik_m": round(r["derinlik"], 2),
                         "taskina_mesafe_m": round(r["mesafe"])})
    alan = gpd.read_file(PROC / "kadikoy_toplanma_alanlari.geojson")
    alan["derinlik"] = nokta_derinligi(alan, tif, 0)
    alan["mesafe"] = taskina_mesafe(alan, senaryo)
    for _, r in alan[alan["mesafe"] <= YAKIN_M].iterrows():
        satirlar.append({"senaryo": senaryo, "tur": "toplanma_alani",
                         "ad": f"{r['ad']} ({r['mahalle']})",
                         "derinlik_m": round(r["derinlik"], 2),
                         "taskina_mesafe_m": round(r["mesafe"]),
                         "dogrulandi": bool(r["dogrulandi"])})
    iskele_mod = __import__("importlib").util
    spec = iskele_mod.spec_from_file_location("dag", PROJE / "src" /
                                               "05_kadikoy_dagitim_simulasyonu.py")
    dag = iskele_mod.module_from_spec(spec)
    spec.loader.exec_module(dag)
    isk = gpd.GeoDataFrame({"ad": list(dag.ISKELELER)}, geometry=gpd.points_from_xy(
        [v[1] for v in dag.ISKELELER.values()], [v[0] for v in dag.ISKELELER.values()]),
        crs=4326)
    isk["derinlik"] = nokta_derinligi(isk, tif, ISKELE_YARICAP_M)
    for _, r in isk.iterrows():
        satirlar.append({"senaryo": senaryo, "tur": "iskele", "ad": r["ad"],
                         "derinlik_m": round(r["derinlik"], 2),
                         "hasar_olasiligi": round(float(iskele_hasar_olasiligi(
                             r["derinlik"])), 3)})
    return pd.DataFrame(satirlar)


def yol_maruziyeti(senaryo, kenar):
    d = kenar_derinligi(kenar, derinlik_yolu(senaryo))
    uz = kenar["length"].to_numpy() / 1000
    acil = kenar["acil_yol"].to_numpy()
    return {"senaryo": senaryo,
            "taskindaki_yol_km": round(float(uz[d > 0].sum()), 1),
            "taskindaki_acil_yol_km": round(float(uz[(d > 0) & acil].sum()), 1),
            "derinlik_1m_ustu_yol_km": round(float(uz[d >= 1].sum()), 1),
            "beklenen_kapali_yol_km": round(float((uz * yol_kapanma_olasiligi(d)).sum()),
                                            1)}


def main():
    CIKTI.mkdir(parents=True, exist_ok=True)
    mah = gpd.read_file(RAW / "osm" / "istanbul_mahalleler.geojson")
    log("1/4 - Yukseklik modeli ve kara/deniz maskesi hazirlaniyor...")
    dem_hazirla(mah)
    with rasterio.open(DEM) as src:
        kot = src.read(1).astype(float)
        tr, crs, prof = src.transform, src.crs, src.profile
    kara = features.rasterize(((g, 1) for g in mah.geometry), out_shape=kot.shape,
                              transform=tr, fill=0, all_touched=False).astype(bool)
    kad = mah[mah["ilce"] == ILCE].reset_index(drop=True)
    idler = {m: i + 1 for i, m in enumerate(kad["mahalle"])}
    mah_id = features.rasterize(((g, idler[m]) for g, m in zip(kad.geometry,
                                                                  kad["mahalle"])),
                                out_shape=kot.shape, transform=tr, fill=0)
    lat = (tr.f + tr.e * kot.shape[0] / 2)
    piksel_m2 = abs(tr.a * 111320 * np.cos(np.radians(lat)) * tr.e * 110574)
    log(f"   {kot.shape[1]}x{kot.shape[0]} piksel, piksel ~{piksel_m2:.0f} m2, "
        f"deniz %{100 * (~kara).mean():.0f}")

    log("2/4 - Dolum seviyesi hesaplaniyor (priority-flood)...")
    seviye = dolum_seviyesi(kot, ~kara)

    log("3/4 - Senaryolar IBB tablolarina kalibre ediliyor...")
    tablo = pd.read_csv(TABLO)
    kalib = []
    prof.update(dtype="float32", nodata=None, compress="deflate")
    for sen in SENARYOLAR:
        d, k = kalibre_et(kot, seviye, mah_id, piksel_m2, tablo[tablo["senaryo"] == sen],
                          idler)
        kalib.append(k)
        with rasterio.open(derinlik_yolu(sen), "w", **prof) as dst:
            dst.write(d, 1)
        poli = [shape(g) for g, v in features.shapes((d > 0).astype("uint8"), transform=tr)
                if v == 1]
        gpd.GeoDataFrame({"senaryo": [sen] * len(poli)}, geometry=poli, crs=crs).dissolve(
            "senaryo").to_file(CIKTI / f"kadikoy_tsunami_alani_{sen}.geojson",
                               driver="GeoJSON")
        log(f"   {sen}: {(d > 0).sum() * piksel_m2 / 1e6:.2f} km2 taskin "
            f"(IBB {tablo.loc[tablo['senaryo'] == sen, 'su_basma_alani_m2'].sum() / 1e6:.2f})")
    kalib = pd.concat(kalib)
    kalib.to_csv(CIKTI / "kalibrasyon.csv", index=False, encoding="utf-8-sig")

    log("4/4 - Maruziyet (tesisler, toplanma alanlari, iskeleler, yollar)...")
    rota_spec = __import__("importlib").util.spec_from_file_location(
        "rota", PROJE / "src" / "03_kadikoy_rota_analizi.py")
    rota = __import__("importlib").util.module_from_spec(rota_spec)
    rota_spec.loader.exec_module(rota)
    _, kenar = rota.yol_agini_hazirla()
    kenar = rota.kenarlara_risk_ata(kenar)
    mar = pd.concat([maruziyet(s) for s in SENARYOLAR], ignore_index=True)
    mar.to_csv(CIKTI / "maruziyet.csv", index=False, encoding="utf-8-sig")
    yol = pd.DataFrame([yol_maruziyeti(s, kenar) for s in SENARYOLAR])
    yol.to_csv(CIKTI / "yol_maruziyeti.csv", index=False, encoding="utf-8-sig")

    # Bina hasari (beklenen deger, uc kirilganlik duzeyi)
    risk = pd.read_csv(PROC / "istanbul_mahalle_risk.csv", encoding="utf-8-sig")
    risk = risk[risk["ilce"] == ILCE]
    q = dict(zip(risk["mahalle"], risk["agir_hasar_orani"]))
    bina = pd.concat([beklenen_bina_hasari(s, dz, q) for s in SENARYOLAR
                      for dz in BINA_KIRILGANLIK], ignore_index=True)
    bina.to_csv(CIKTI / "bina_hasari.csv", index=False, encoding="utf-8-sig")
    deprem_cok = risk.set_index("mahalle")["cok_agir_hasarli_bina_sayisi"]

    log("\n=== KALIBRASYON (model / IBB) ===")
    for _, r in kalib.iterrows():
        log(f"  {r['senaryo']:4s} {r['mahalle']:12s} alan {r['alan_model_m2'] / 1e3:5.0f} / "
            f"{r['alan_ibb_m2'] / 1e3:5.0f} bin m2 | ort derinlik {r['ort_derinlik_model']:4.2f}"
            f" / {r['ort_derinlik_ibb']:4.2f} (ham {r['ham_ort_derinlik']:4.2f}) | "
            f"maks {r['max_derinlik_model']:5.2f} / {r['max_derinlik_ibb']:5.2f}")
    log("\n=== TSUNAMI BINA HASARI (beklenen; deprem agir hasarlilar dusulmus) ===")
    oz = bina.groupby(["senaryo", "kirilganlik"], sort=False)[
        ["suyla_temas_bina", "beklenen_yikilma", "beklenen_agir_yikilmayan"]].sum()
    log(oz.round(0).to_string())
    log(f"  Karsilastirma: depremin Kadikoy'deki beklenen cok agir hasarli bina sayisi "
        f"{int(deprem_cok.sum())}")
    orta = bina[(bina["kirilganlik"] == "orta")].pivot(
        index="mahalle", columns="senaryo", values="beklenen_yikilma")
    orta["deprem_cok_agir"] = deprem_cok.reindex(orta.index)
    log("  Orta kirilganlik, mahalle bazinda beklenen yikilma (deprem cok agir ile):")
    log(orta.round(1).to_string())

    log("\n=== YOL AGI ===")
    log(yol.to_string(index=False))
    log("\n=== TASKIN ALANINDAKI TESISLER / ALANLAR ===")
    for sen in SENARYOLAR:
        m = mar[mar["senaryo"] == sen]
        log(f"  {sen} ({SENARYO_ACIKLAMA[sen]}):")
        for tur, g in m.groupby("tur"):
            log(f"    {tur:15s} {len(g):3d}: " + "; ".join(
                f"{a[:34]} " + (f"{d:.1f} m" if m == 0 or pd.isna(m) else f"[{m:.0f} m yakininda]")
                for a, d, m in zip(g["ad"], g["derinlik_m"],
                                   g.get("taskina_mesafe_m", pd.Series(0, index=g.index)))))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
