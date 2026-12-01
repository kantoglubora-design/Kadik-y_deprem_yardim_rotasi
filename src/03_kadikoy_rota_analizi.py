# -*- coding: utf-8 -*-
"""
03 - KADIKOY DEPREM SONRASI ERISILEBILIRLIK VE YARDIM ROTASI ANALIZI

Girdiler (00, 00b ve 01 numarali scriptler uretir):
  data/raw/osm/kadikoy_yol_agi.graphml                OSM arac yol agi
  data/processed/istanbul_mahalle_risk.geojson        mahalle risk skorlari
  data/processed/kadikoy_mudahale_tesisleri.geojson   itfaiye, hastane, 112, polis
  data/processed/kadikoy_toplanma_alanlari.geojson    resmi toplanma alanlari
  data/processed/kadikoy_acil_ulasim_yollari.geojson  IBB 1. derece acil yollar

Zeytinburnu surumune (src/eski/02_...) gore farklar:
  1. Mesafe yerine SEYAHAT SURESI (deprem sonrasi icin dusurulmus hizlarla).
  2. Her yol parcasi icin fiziksel bir KAPANMA OLASILIGI:
       - enkaz: mahallenin bina yikilma orani x yol genislik sinifi x yol
         boyunca bina sayisi
       - kopru / viyaduk / tunel hasari
       - zemin/altyapi (IBB boru hasari yogunlugu, dolayli gosterge)
       - IBB 1. derece acil ulasim yolu ise azaltilir (park yasagi, oncelikli
         temizleme)
  3. Tek bir deterministik "en riskli %15 kapali" senaryosu yerine MONTE
     CARLO: her senaryoda her yol kendi olasiligiyla kapanir; N senaryo
     boyunca her noktaya itfaiyeden ulasim suresi ve en yakin hastaneye
     ulasim suresi dagilimi hesaplanir.
  4. Tek kaynak -> tek hedef yerine: TUM itfaiyeler -> TUM dogrulanmis
     toplanma alanlari ve mahalleler (erisilebilirlik haritasi).
  5. "En guvenilir rota": sure + kapanma riski dengesi
       maliyet = sure_sn + LAMBDA_SN * (-ln(1 - p_kapanma))
     (her kenarin kapanma ihtimali, tahmini bir bekleme/sapma suresiyle
      cezalandirilir; tum rotanin acik kalma olasiligi = carpim(1 - p))

Ciktilar:
  data/processed/kadikoy_toplanma_erisim.csv
  data/processed/kadikoy_mahalle_erisim.csv
  data/processed/kadikoy_yol_kapanma.geojson
  data/processed/kadikoy_ornek_rotalar.csv
  examples/kadikoy_deprem_rota_haritasi.html

Kullanim:
    python src/03_kadikoy_rota_analizi.py               # 300 senaryo
    python src/03_kadikoy_rota_analizi.py --senaryo 1000 --tohum 7
"""

import argparse
import ast
import os
import math
import sys
from pathlib import Path

import folium
import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parametreler import P  # noqa: E402  (data/parametreler.csv)

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
PROC = PROJE / "data" / "processed"
ORNEK = PROJE / "examples"
ILCE = "Kadıköy"
UTM = 32635

# -----------------------------------------------------------------
# MODEL VARSAYIMLARI
# Fiziksel parametrelerin kaynagi, gerekcesi ve dusuk/orta/yuksek degerleri:
# data/parametreler.csv (P("AD") ile okunur). Buradaki tablolar yalnizca yol
# sinifina gore GORELI dagilimi verir; olcek carpani tablodan gelir.
# -----------------------------------------------------------------
# Deprem sonrasi acil arac hizi (km/s): enkaz, panik trafigi, hasarli yollar
# nedeniyle normal hiz limitlerinin belirgin altinda (x HIZ_CARPANI).
HIZ_KMH_TABAN = {
    "motorway": 60, "trunk": 50, "primary": 40, "secondary": 35, "tertiary": 30,
    "unclassified": 25, "residential": 20, "living_street": 10, "busway": 30,
    "service": 15,
}
HIZ_KMH = {k: v * P("HIZ_CARPANI") for k, v in HIZ_KMH_TABAN.items()}
LINK_HIZ_FARKI = 10  # "_link" rampalari ana yoldan bu kadar yavas

# Yola yikilan bir binanin yolu TAMAMEN kapatma olasiligi (yol sinifina gore).
# Genis yolda enkaz bir seridi kapatir ama arac gecebilir; dar sokakta gecemez.
ENKAZ_KAPATMA_TABAN = {
    "motorway": 0.0, "trunk": 0.02, "primary": 0.08, "secondary": 0.15,
    "tertiary": 0.25, "busway": 0.10, "unclassified": 0.35, "residential": 0.50,
    "living_street": 0.70, "service": 0.50,
}
ENKAZ_KAPATMA = {k: min(1.0, v * P("ENKAZ_CARPANI"))
                 for k, v in ENKAZ_KAPATMA_TABAN.items()}
BINA_CEPHE_M = P("BINA_CEPHE_M")       # veri: IBB bina sayisi / OSM yol uzunlugu
KOPRU_HASAR_P = P("KOPRU_HASAR_P")     # kopru / viyaduk / ust gecit
TUNEL_HASAR_P = P("TUNEL_HASAR_P")
ZEMIN_KATSAYI = P("ZEMIN_KATSAYI")     # boru hasari / km2 basina ek kapanma
ZEMIN_UST_SINIR = 0.10
ACIL_YOL_CARPAN = P("ACIL_YOL_CARPAN") # 1. derece acil ulasim yolunda carpan

# --- Dogrulama / senaryo karsilastirmasi (src/10_model_dogrulama.py) ---
# Normal kosullarda etkisiz (KAPANMA_EK = 0, HASAR_CARPANI = 1).
KAPANMA_EK = P("KAPANMA_EK")           # her kenarin olasiligina eklenen sabit
HASAR_CARPANI = P("HASAR_CARPANI")     # bina yikilma orani carpani (yuksek hasar)
KUMELENME_SIGMA = P("KUMELENME_SIGMA") # kumelenmis hasarda mahalle carpani log-std
# Kapanmalarin nasil orneklenecegi (ortam degiskeni DEPREM_KAPANMA_MODELI):
#   model      : her kenar kendi olasiligiyla, bagimsiz (varsayilan)
#   yok        : hicbir yol kapanmaz (normal yol agi)
#   rastgele   : ayni BEKLENEN kapanma sayisi, ama tum kenarlara esit olasilik
#                (riskten bagimsiz rastgele ariza - ag dayanikliligi literaturunde
#                 "random failure", Albert, Jeong & Barabasi 2000)
#   kumelenmis : mahalle bazinda ortak bir carpan (log-normal, ort. 1) ile
#                olasiliklar birlikte artar/azalir - hasarin mekansal korelasyonu
#                (Jayaram & Baker 2009)
#   kritik     : beklenen kapanma sayisi kadar EN KRITIK kenar (seyahat suresine
#                gore kenar arasiligi / betweenness) her senaryoda kapali
#                ("targeted attack", Albert vd. 2000) - en kotu durum
KAPANMA_MODELI = os.environ.get("DEPREM_KAPANMA_MODELI", "model").strip() or "model"
ACIL_YOL_TAMPON_M = 15   # kenarin acil yol cizgisine bu mesafede olmasi gerekir
ACIL_YOL_ORAN = 0.7      # ... uzunlugunun en az %70'i

ESIK_DK = 10             # "kabul edilebilir" itfaiye / hastane ulasim suresi
# En guvenilir rota: kapanma riskinin sure karsiligi (sn). Kadikoy gibi sik
# izgarali agda kapali yolu dolasmak ~1-2 dk surdugu icin dusuk tutulmali;
# --lambda ile denenebilir (0 = en hizli rota ile ayni).
LAMBDA_SN = 120
DONUS_CEZASI_SN = 60     # kapali yola varip geri donme / manevra suresi
ERISIM_YARICAP_M = P("ERISIM_YARICAP_M")  # ekip son metreleri yuruyebilir: yaricaptaki
                         # herhangi bir yol dugumune arac ulasirsa alan "erisilebilir"
TESIS_YAKALAMA_M = 250   # tesis en yakin yol dugumune bundan uzaksa analiz disi
N_ORNEK_ROTA = 5         # haritada gosterilecek ornek rota sayisi
HARITA_TAMPON_M = 700    # haritada / cikti dosyasinda gosterilecek yol alani

# Tsunami senaryosu (None = tsunami yok). "PIN", "LSBC" veya "LSY" verilirse
# 06_tsunami_taskin.py'nin urettigi derinlik rasterindan her yol kenarina
# tsunami kapanma olasiligi eklenir ve cikti dosya adlarina sonek gelir.
TSUNAMI_SENARYO = None


def sonek():
    return f"_tsunami_{TSUNAMI_SENARYO}" if TSUNAMI_SENARYO else ""


def tsunami_modulu():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "tsunami", PROJE / "src" / "06_tsunami_taskin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def log(msg):
    print(msg, flush=True)


def ilk_deger(v):
    """OSM etiketleri bazen liste ("['residential', 'living_street']")."""
    if isinstance(v, str) and v.startswith("["):
        try:
            v = ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return v
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


def serit_sayisi(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if isinstance(v, str) and v.startswith("["):
        try:
            v = ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return None
    vals = v if isinstance(v, (list, tuple)) else [v]
    sayilar = []
    for x in vals:
        try:
            sayilar.append(int(float(x)))
        except (TypeError, ValueError):
            pass
    return max(sayilar) if sayilar else None


# -----------------------------------------------------------------
# 1) YOL AGI + KENAR OZELLIKLERI
# -----------------------------------------------------------------
def yol_agini_hazirla():
    log("1/6 - Yol agi yukleniyor...")
    G = ox.load_graphml(RAW / "osm" / "kadikoy_yol_agi.graphml")
    # Acil araclar deprem sonrasi tek yonlu sokaklari ters yonde de kullanabilir
    # varsayimiyla yonsuz agla calisiyoruz.
    Gu = ox.convert.to_undirected(G)
    dugum, kenar = ox.graph_to_gdfs(Gu)
    kenar = kenar.reset_index()

    kenar["sinif"] = kenar["highway"].map(ilk_deger).astype(str)
    taban = kenar["sinif"].str.replace("_link", "", regex=False)
    hiz = taban.map(HIZ_KMH).fillna(20)
    hiz = hiz - np.where(kenar["sinif"].str.endswith("_link"), LINK_HIZ_FARKI, 0)
    kenar["hiz_kmh"] = hiz.clip(lower=10)
    kenar["sure_sn"] = kenar["length"] / (kenar["hiz_kmh"] / 3.6)
    kenar["serit"] = kenar["lanes"].map(serit_sayisi) if "lanes" in kenar else None
    kenar["kopru"] = kenar.get("bridge", pd.Series(index=kenar.index)).notna()
    kenar["tunel"] = kenar.get("tunnel", pd.Series(index=kenar.index)).notna()
    log(f"   {len(dugum)} dugum, {len(kenar)} kenar (yonsuz)")
    return dugum, kenar


def kenarlara_risk_ata(kenar):
    log("2/6 - Kenarlara mahalle riski ve kapanma olasiligi ataniyor...")
    risk = gpd.read_file(PROC / "istanbul_mahalle_risk.geojson")
    risk = risk[risk.geometry.notna()]
    xmin, ymin, xmax, ymax = kenar.total_bounds
    risk = risk.cx[xmin - 0.01:xmax + 0.01, ymin - 0.01:ymax + 0.01].to_crs(UTM)

    ku = kenar.to_crs(UTM)
    orta = gpd.GeoDataFrame(geometry=ku.geometry.interpolate(0.5, normalized=True),
                            crs=UTM)
    j = gpd.sjoin_nearest(orta, risk[["mahalle", "ilce", "bina_yikilma_olasiligi",
                                      "boru_hasari_km2", "risk_skoru", "geometry"]],
                          how="left")
    j = j[~j.index.duplicated()]
    for c in ["mahalle", "ilce", "bina_yikilma_olasiligi", "boru_hasari_km2",
              "risk_skoru"]:
        kenar[c] = j[c].values

    # IBB 1. derece acil ulasim yollari
    acil = gpd.read_file(PROC / "kadikoy_acil_ulasim_yollari.geojson").to_crs(UTM)
    tampon = acil.buffer(ACIL_YOL_TAMPON_M).union_all()
    oran = ku.geometry.intersection(tampon).length / ku.geometry.length.clip(lower=0.1)
    kenar["acil_yol"] = (oran >= ACIL_YOL_ORAN).values

    # --- Kapanma olasiligi ---
    taban = kenar["sinif"].str.replace("_link", "", regex=False)
    k = taban.map(ENKAZ_KAPATMA).fillna(0.35)
    serit = kenar["serit"].astype(float)
    k = np.where(serit >= 3, k * 0.5, k)
    k = np.where((serit == 1) & (taban == "residential"), np.minimum(k * 1.2, 1), k)
    n_bina = np.where(kenar["kopru"] | kenar["tunel"], 0,
                      2 * kenar["length"] / BINA_CEPHE_M)
    q = (kenar["bina_yikilma_olasiligi"].fillna(0) * HASAR_CARPANI).clip(upper=1.0)
    p_enkaz = 1 - np.power(1 - q * k, n_bina)
    p_yapi = np.where(kenar["kopru"], KOPRU_HASAR_P,
                      np.where(kenar["tunel"], TUNEL_HASAR_P, 0.0))
    p_zemin = np.minimum(kenar["boru_hasari_km2"].fillna(0) * ZEMIN_KATSAYI,
                         ZEMIN_UST_SINIR)
    p = 1 - (1 - p_enkaz) * (1 - p_yapi) * (1 - p_zemin)
    p = np.where(kenar["acil_yol"], p * ACIL_YOL_CARPAN, p)
    p = p + KAPANMA_EK
    kenar["p_enkaz"] = np.round(p_enkaz, 4)
    kenar["p_kapanma"] = np.clip(p, 0, 0.999)

    # --- Tsunami (istege bagli): taskindaki yollar enkaz/molozla kapanir.
    # Acil yol carpani tsunami payina uygulanmaz (park yasagi molozu onlemez).
    kenar["tsunami_derinlik"] = 0.0
    kenar["p_tsunami"] = 0.0
    if TSUNAMI_SENARYO:
        ts = tsunami_modulu()
        tif = ts.derinlik_yolu(TSUNAMI_SENARYO)
        if not tif.exists():
            raise SystemExit(f"{tif.name} yok: once src/06_tsunami_taskin.py calistirin")
        d = ts.kenar_derinligi(kenar, tif)
        pt = ts.yol_kapanma_olasiligi(d)
        kenar["tsunami_derinlik"] = np.round(d, 2)
        kenar["p_tsunami"] = np.round(pt, 4)
        kenar["p_kapanma"] = np.clip(1 - (1 - kenar["p_kapanma"]) * (1 - pt), 0, 0.999)
        log(f"   Tsunami ({TSUNAMI_SENARYO}): {int((d > 0).sum())} kenar taskinda, "
            f"{kenar.loc[d > 0, 'length'].sum() / 1000:.1f} km")

    log(f"   1. derece acil yol olarak isaretlenen kenar: {kenar['acil_yol'].sum()} "
        f"({kenar.loc[kenar['acil_yol'], 'length'].sum() / 1000:.1f} km)")
    log(f"   Kapanma olasiligi: ortalama {kenar['p_kapanma'].mean():.3f}, "
        f"medyan {kenar['p_kapanma'].median():.3f}, "
        f">%30 olan kenar {(kenar['p_kapanma'] > 0.3).sum()}")
    return kenar


# -----------------------------------------------------------------
# 3) TESISLERI VE HEDEFLERI YOL AGINA BAGLA
# -----------------------------------------------------------------
class Yakalayici:
    def __init__(self, dugum):
        self.osmid = dugum.index.to_numpy()
        xy = dugum.to_crs(UTM).geometry
        self.agac = cKDTree(np.c_[xy.x, xy.y])

    def __call__(self, gdf):
        xy = gdf.to_crs(UTM).geometry
        mesafe, i = self.agac.query(np.c_[xy.x, xy.y])
        return self.osmid[i], mesafe

    def yakindakiler(self, gdf, yaricap):
        """Her nokta icin yaricap icindeki TUM dugumler (en az en yakini)."""
        xy = gdf.to_crs(UTM).geometry
        pts = np.c_[xy.x, xy.y]
        _, en_yakin = self.agac.query(pts)
        listeler = self.agac.query_ball_point(pts, yaricap)
        return [[self.osmid[j] for j in sorted(set(l) | {e})]
                for l, e in zip(listeler, en_yakin)]


def tesisleri_bagla(dugum):
    log("3/6 - Tesisler ve toplanma alanlari yol agina baglaniyor...")
    yak = Yakalayici(dugum)
    tesis = gpd.read_file(PROC / "kadikoy_mudahale_tesisleri.geojson")
    tesis["dugum"], tesis["yakalama_m"] = yak(tesis)
    disarida = tesis["yakalama_m"] > TESIS_YAKALAMA_M
    for tur in ["itfaiye", "hastane", "112_acil"]:
        t = tesis[tesis["tur"] == tur]
        d = t[disarida.loc[t.index]]
        log(f"   {tur:9s}: {(~disarida.loc[t.index]).sum()} analizde"
            + (f", {len(d)} yol agi disinda ({', '.join(d['ad'].str[:28])})"
               if len(d) else ""))
    tesis = tesis[~disarida]

    alan = gpd.read_file(PROC / "kadikoy_toplanma_alanlari.geojson")
    alan["dugum"], alan["yakalama_m"] = yak(alan)
    alan["erisim_dugumleri"] = yak.yakindakiler(alan, ERISIM_YARICAP_M)
    alan["erisim_noktasi_sayisi"] = alan["erisim_dugumleri"].map(len)
    log(f"   Toplanma alani: {alan['dogrulandi'].sum()} dogrulanmis (analizde), "
        f"{(~alan['dogrulandi']).sum()} dogrulanmamis (yalnizca haritada)")
    return tesis, alan


# -----------------------------------------------------------------
# 4) MONTE CARLO
# -----------------------------------------------------------------
def tekil_kenarlar(kenar, dugum):
    """Paralel kenarlardan en hizlisini tut; scipy icin indeks dizileri uret."""
    idx = {o: i for i, o in enumerate(dugum.index)}
    k = kenar.assign(a=kenar["u"].map(idx), b=kenar["v"].map(idx))
    k["a"], k["b"] = np.minimum(k["a"], k["b"]), np.maximum(k["a"], k["b"])
    k = k[k["a"] != k["b"]].sort_values("sure_sn").drop_duplicates(["a", "b"])
    return k, idx


_KAPANMA_ON = {}


KRITIK_KAYNAKLAR = None   # itfaiye dugum indeksleri; 03/05 ana akisinda atanir


def _kritik_kenarlar(k, adet):
    """Hizmet icin en kritik 'adet' kenar: itfaiyelerden tum dugumlere en hizli
    rota agacinda, ALTINDA en cok dugum tasiyan kenarlar (agacin govdesi).
    Kapanirsa en cok noktanin rotasi bozulan kenarlar; analiz edilen hizmete
    gore tanimlanmis hedefli saldiri (Albert vd. 2000'deki 'attack' kavrami)."""
    if KRITIK_KAYNAKLAR is None:
        raise SystemExit("kritik model icin KRITIK_KAYNAKLAR (itfaiye dugumleri) atanmali")
    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    n = int(max(a.max(), b.max())) + 1
    M = csr_matrix((k["sure_sn"].to_numpy() + 0.01, (a, b)), shape=(n, n))
    d, onc = dijkstra(M, directed=False, indices=list(KRITIK_KAYNAKLAR), min_only=True,
                      return_predecessors=True)[:2]
    boyut = np.ones(n)
    for v in np.argsort(-d):                      # uzaktan yakina: alt agac boyutu
        if np.isfinite(d[v]) and onc[v] >= 0:
            boyut[onc[v]] += boyut[v]
    satir = {(min(x, y), max(x, y)): i for i, (x, y) in enumerate(zip(a, b))}
    puan = np.zeros(len(k))
    for v in range(n):
        if np.isfinite(d[v]) and onc[v] >= 0:
            i = satir.get((min(v, onc[v]), max(v, onc[v])))
            if i is not None:
                puan[i] = boyut[v]
    maske = np.zeros(len(k), bool)
    maske[np.argsort(-puan)[:adet]] = True
    return maske


def kapanma_ornekle(rng, k):
    """Bir senaryo icin acik kenar maskesi (True = acik). KAPANMA_MODELI'ne gore.
    'model' secenegi onceki surumle ayni rastgele sayi dizisini kullanir."""
    p = k["p_kapanma"].to_numpy()
    if KAPANMA_MODELI == "model":
        return rng.random(len(k)) >= p
    anahtar = (id(k), KAPANMA_MODELI)
    if anahtar not in _KAPANMA_ON:
        if KAPANMA_MODELI == "yok":
            _KAPANMA_ON[anahtar] = None
        elif KAPANMA_MODELI == "rastgele":
            _KAPANMA_ON[anahtar] = float(p.mean())
        elif KAPANMA_MODELI == "kumelenmis":
            kod, grup = np.unique(k["mahalle"].fillna("?").to_numpy(), return_inverse=True)
            _KAPANMA_ON[anahtar] = (grup, len(kod))
        elif KAPANMA_MODELI == "kritik":
            _KAPANMA_ON[anahtar] = _kritik_kenarlar(k, int(round(p.sum())))
        else:
            raise SystemExit(f"Bilinmeyen DEPREM_KAPANMA_MODELI: {KAPANMA_MODELI}")
        log(f"   Kapanma modeli: {KAPANMA_MODELI}")
    on = _KAPANMA_ON[anahtar]
    if KAPANMA_MODELI == "yok":
        return np.ones(len(k), bool)
    if KAPANMA_MODELI == "rastgele":
        return rng.random(len(k)) >= on
    if KAPANMA_MODELI == "kumelenmis":
        grup, n = on
        s2 = KUMELENME_SIGMA ** 2
        carpan = rng.lognormal(-s2 / 2, KUMELENME_SIGMA, size=n)   # ortalama 1
        return rng.random(len(k)) >= np.clip(p * carpan[grup], 0, 0.999)
    return ~on    # kritik: deterministik


def monte_carlo(k, n_dugum, kaynaklar_itf, kaynaklar_has, n_senaryo, tohum):
    log(f"4/6 - Monte Carlo: {n_senaryo} senaryo...")
    rng = np.random.default_rng(tohum)
    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    w = k["sure_sn"].to_numpy() + 0.01   # sifir agirlik = kenar yok sayilmasin
    p = k["p_kapanma"].to_numpy()

    def sureler(acik):
        M = csr_matrix((w[acik], (a[acik], b[acik])), shape=(n_dugum, n_dugum))
        itf = dijkstra(M, directed=False, indices=kaynaklar_itf, min_only=True)
        has = dijkstra(M, directed=False, indices=kaynaklar_has, min_only=True)
        return itf.astype(np.float32), has.astype(np.float32)

    taban_itf, taban_has = sureler(np.ones(len(k), bool))
    itf = np.empty((n_senaryo, n_dugum), np.float32)
    has = np.empty((n_senaryo, n_dugum), np.float32)
    kapali_sayisi = np.empty(n_senaryo)
    for s in range(n_senaryo):
        acik = kapanma_ornekle(rng, k)
        kapali_sayisi[s] = (~acik).sum()
        itf[s], has[s] = sureler(acik)
        if (s + 1) % 100 == 0:
            log(f"   {s + 1}/{n_senaryo} senaryo tamamlandi")
    log(f"   Senaryo basina kapali yol parcasi: ortalama {kapali_sayisi.mean():.0f} "
        f"/ {len(k)} (%{100 * kapali_sayisi.mean() / len(k):.1f})")
    return taban_itf, taban_has, itf, has


def ozet(taban, dagilim, dugum_idx):
    d = dagilim[:, dugum_idx]
    ulasilamaz = np.isinf(d).mean(axis=0)
    with np.errstate(invalid="ignore"):
        # method="higher": ulasilamaz (inf) senaryolarda inf-inf=nan olmasin
        medyan = np.percentile(d, 50, axis=0, method="higher") / 60
        p90 = np.percentile(d, 90, axis=0, method="higher") / 60
    esik = (d <= ESIK_DK * 60).mean(axis=0)
    return {"taban_dk": np.round(taban[dugum_idx] / 60, 1),
            "medyan_dk": np.round(medyan, 1), "p90_dk": np.round(p90, 1),
            "esik_ici_olasilik": np.round(esik, 3),
            "ulasilamaz_olasilik": np.round(ulasilamaz, 3)}


# -----------------------------------------------------------------
# 5) EN HIZLI vs EN GUVENILIR ROTA
# -----------------------------------------------------------------
def rota_grafi(k, dugum, lam):
    H = nx.Graph()
    osm = dugum.index.to_numpy()
    for a, b, s, p, geom in zip(k["a"], k["b"], k["sure_sn"], k["p_kapanma"],
                                k["geometry"]):
        H.add_edge(osm[a], osm[b], sure=s, p=p,
                   maliyet=s + lam * -math.log(1 - p), geom=geom)
    return H


def rota_ozeti(H, yol):
    sure = sum(H[u][v]["sure"] for u, v in zip(yol, yol[1:]))
    acik = math.prod(1 - H[u][v]["p"] for u, v in zip(yol, yol[1:]))
    uzun = sum(H[u][v]["geom"].length for u, v in zip(yol, yol[1:]))
    return sure / 60, acik


def rota_koordinatlari(H, dugum, yol):
    koord = []
    for u, v in zip(yol, yol[1:]):
        g = list(H[u][v]["geom"].coords)
        bas = (dugum.at[u, "x"], dugum.at[u, "y"])
        if math.dist(g[0], bas) > math.dist(g[-1], bas):
            g = g[::-1]
        koord.extend((y, x) for x, y in (g if not koord else g[1:]))
    return koord


def ornek_rotalar(H, dugum, alan_erisim, tesis):
    log("5/6 - Ornek rotalar (en hizli vs en guvenilir) hesaplaniyor...")
    itf = tesis[tesis["tur"] == "itfaiye"]
    # En riskli mahallelerde, itfaiye erisimi en kotu olan dogrulanmis alanlar
    adaylar = alan_erisim[alan_erisim["dogrulandi"]].sort_values(
        ["mahalle_risk", "itf_esik_ici_olasilik"], ascending=[False, True])
    secilen = adaylar.groupby("mahalle", sort=False).head(1).head(N_ORNEK_ROTA)
    rotalar = []
    for _, hedef in secilen.iterrows():
        enkisa = None
        for _, f in itf.iterrows():
            try:
                s = nx.shortest_path_length(H, f["dugum"], hedef["dugum"], weight="sure")
            except nx.NetworkXNoPath:
                continue
            if enkisa is None or s < enkisa[0]:
                enkisa = (s, f)
        if enkisa is None:
            continue
        f = enkisa[1]
        hizli = nx.shortest_path(H, f["dugum"], hedef["dugum"], weight="sure")
        guven = nx.shortest_path(H, f["dugum"], hedef["dugum"], weight="maliyet")
        s1, a1 = rota_ozeti(H, hizli)
        s2, a2 = rota_ozeti(H, guven)
        rotalar.append({
            "kaynak": f["ad"], "hedef": hedef["ad"], "hedef_mahalle": hedef["mahalle"],
            "hedef_dugum": hedef["dugum"],
            "hizli_sure_dk": round(s1, 1), "hizli_acik_kalma": round(a1, 3),
            "guvenli_sure_dk": round(s2, 1), "guvenli_acik_kalma": round(a2, 3),
            "hizli_yol": hizli, "guvenli_yol": guven,
            "hizli_koord": rota_koordinatlari(H, dugum, hizli),
            "guvenli_koord": rota_koordinatlari(H, dugum, guven)})
    return rotalar


def rota_simulasyonu(k, dugum, idx, rotalar, n_senaryo, tohum):
    """Ekip kapanmalari ONCEDEN BILMIYOR: planlanan rotayi izler, kapali bir
    kenara geldiginde DONUS_CEZASI_SN kaybeder ve o noktadan (artik cevreyi
    gormus olarak) acik yollardan en kisa yolla devam eder. Bu, Monte Carlo
    erisilebilirlik analizindeki 'tam bilgi' varsayimindan daha gercekci ve
    en guvenilir rotanin asil faydasini olcer."""
    if not rotalar:
        return
    rng = np.random.default_rng(tohum + 1)
    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    w = k["sure_sn"].to_numpy() + 0.01
    p = k["p_kapanma"].to_numpy()
    satir = {(x, y): i for i, (x, y) in enumerate(zip(a, b))}
    hedefler = sorted({idx[r["hedef_dugum"]] for r in rotalar})
    hedef_sira = {h: i for i, h in enumerate(hedefler)}

    def yol_kenarlari(yol):
        ii = [idx[n] for n in yol]
        return [(satir[(min(x, y), max(x, y))], x, y) for x, y in zip(ii, ii[1:])]

    planlar = [(r, s, yol_kenarlari(r[f"{s}_yol"])) for r in rotalar
               for s in ("hizli", "guvenli")]
    sonuc = {(id(r), s): [] for r, s, _ in planlar}
    for _ in range(n_senaryo):
        acik = kapanma_ornekle(rng, k)
        M = csr_matrix((w[acik], (a[acik], b[acik])), shape=(len(dugum), len(dugum)))
        kalan = dijkstra(M, directed=False, indices=hedefler)
        for r, s, kenarlar in planlar:
            t = 0.0
            for i, x, _y in kenarlar:
                if not acik[i]:
                    t += DONUS_CEZASI_SN + kalan[hedef_sira[idx[r["hedef_dugum"]]], x]
                    break
                t += w[i]
            sonuc[(id(r), s)].append(t / 60)

    log(f"   Gercekci simulasyon ({n_senaryo} senaryo; ekip kapanmayi yolda goruyor, "
        f"donus cezasi {DONUS_CEZASI_SN} sn):")
    for r in rotalar:
        for s in ("hizli", "guvenli"):
            t = np.array(sonuc[(id(r), s)])
            sonlu = t[np.isfinite(t)]
            r[f"{s}_sim_ort_dk"] = round(float(sonlu.mean()), 1) if len(sonlu) else None
            r[f"{s}_sim_p90_dk"] = round(float(np.percentile(t, 90, method="higher")), 1)
            r[f"{s}_sim_ulasilamaz"] = round(float(np.isinf(t).mean()), 3)
            r[f"{s}_sim_esik_ici"] = round(float((t <= ESIK_DK).mean()), 3)
        log(f"   {r['kaynak'][:24]:24s} -> {r['hedef'][:28]:28s} ({r['hedef_mahalle']})")
        log(f"      en hizli   : plan {r['hizli_sure_dk']:4.1f} dk, acik kalma "
            f"%{100 * r['hizli_acik_kalma']:3.0f} -> gercekte ort {r['hizli_sim_ort_dk']} dk, "
            f"p90 {r['hizli_sim_p90_dk']} dk, ulasilamaz %{100 * r['hizli_sim_ulasilamaz']:.1f}")
        log(f"      en guvenilir: plan {r['guvenli_sure_dk']:4.1f} dk, acik kalma "
            f"%{100 * r['guvenli_acik_kalma']:3.0f} -> gercekte ort {r['guvenli_sim_ort_dk']} dk, "
            f"p90 {r['guvenli_sim_p90_dk']} dk, ulasilamaz %{100 * r['guvenli_sim_ulasilamaz']:.1f}")


# -----------------------------------------------------------------
# 6) HARITA
# -----------------------------------------------------------------
def renk_p90(dk):
    """Kotu durum (p90) itfaiye ulasim suresine gore renk."""
    if not np.isfinite(dk):
        return "#000000"
    return "#1a9850" if dk <= 4 else "#fdae61" if dk <= 7 else "#d73027"


def renk_risk(r):
    stops = [(0.4, "#fee5d9"), (0.5, "#fcbba1"), (0.6, "#fc9272"), (0.7, "#fb6a4a"),
             (1.01, "#cb181d")]
    return next(c for s, c in stops if r < s)


def harita_olustur(kenar, mahalle, tesis, alan_erisim, rotalar, n_senaryo):
    log("6/6 - Harita olusturuluyor...")
    merkez = mahalle.union_all().centroid
    # Varsayilan altlik OpenStreetMap; CARTO bazi ortamlarda API anahtari istiyor
    m = folium.Map(location=[merkez.y, merkez.x], zoom_start=14, tiles=None,
                   control_scale=True)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap").add_to(m)
    folium.TileLayer("CartoDB positron", name="Açık gri (CARTO)", show=False).add_to(m)

    # Mahalle riski
    fg = folium.FeatureGroup(name="Mahalle risk skoru (İstanbul geneli sıra)")
    for _, r in mahalle.iterrows():
        tip = (f"<b>{r['mahalle']}</b><br>Risk skoru: {r['risk_skoru']:.2f} "
               f"(İstanbul'da {int(r['risk_sirasi_istanbul'])}. / 959)<br>"
               f"Ağır hasarlı bina oranı: %{100 * r['agir_hasar_orani']:.1f}<br>"
               f"Can kaybı tahmini: {r['can_kaybi_sayisi']}<br>"
               f"İtfaiye ≤{ESIK_DK} dk olasılığı: %{100 * r['itf_esik_ici_olasilik']:.0f}"
               f"<br>Hastane ≤{ESIK_DK} dk olasılığı: "
               f"%{100 * r['has_esik_ici_olasilik']:.0f}")
        folium.GeoJson(r.geometry.__geo_interface__,
                       style_function=lambda _, c=renk_risk(r["risk_skoru"]): {
                           "fillColor": c, "color": "#555", "weight": 1,
                           "fillOpacity": 0.45},
                       tooltip=folium.Tooltip(tip)).add_to(fg)
    fg.add_to(m)

    if TSUNAMI_SENARYO:
        ts = tsunami_modulu()
        tsu = gpd.read_file(ts.CIKTI / f"kadikoy_tsunami_alani_{TSUNAMI_SENARYO}.geojson")
        folium.GeoJson(tsu.to_json(), name=f"Tsunami su basma alanı ({TSUNAMI_SENARYO})",
                       style_function=lambda _: {"fillColor": "#2c7fb8", "color": "#08519c",
                                                 "weight": 1, "fillOpacity": 0.45}
                       ).add_to(m)

    # Yol kapanma olasiligi (siniflara bolunmus; dosya boyutu icin)
    siniflar = [(0.30, 1.01, "#b2182b", 4, "Kapanma olasılığı > %30"),
                (0.15, 0.30, "#ef8a62", 3, "Kapanma olasılığı %15-30"),
                (0.05, 0.15, "#fddbc7", 2, "Kapanma olasılığı %5-15")]
    for alt, ust, renk, kalinlik, ad in siniflar:
        sec = kenar[(kenar["p_kapanma"] >= alt) & (kenar["p_kapanma"] < ust)]
        fg = folium.FeatureGroup(name=ad, show=alt >= 0.15)
        folium.GeoJson(
            sec[["geometry"]].assign(geometry=sec.geometry.simplify(0.00002)).to_json(),
            style_function=lambda _, c=renk, k=kalinlik: {"color": c, "weight": k,
                                                         "opacity": 0.85}).add_to(fg)
        fg.add_to(m)

    acil = kenar[kenar["acil_yol"]]
    fg = folium.FeatureGroup(name="İBB 1. derece acil ulaşım yolu")
    folium.GeoJson(acil[["geometry"]].to_json(),
                   style_function=lambda _: {"color": "#2166ac", "weight": 2,
                                             "dashArray": "6,4"}).add_to(fg)
    fg.add_to(m)

    # Toplanma alanlari
    fg = folium.FeatureGroup(name="Toplanma alanları (itfaiye erişimi)")
    fg2 = folium.FeatureGroup(name="Doğrulanmamış toplanma alanları", show=False)
    for _, r in alan_erisim.iterrows():
        if r["dogrulandi"]:
            pop = (f"<b>{r['ad']}</b> ({r['mahalle']})<br>"
                   f"İtfaiye: normal {r['itf_taban_dk']} dk, deprem medyan "
                   f"{r['itf_medyan_dk']} dk, kötü durum (p90) {r['itf_p90_dk']} dk<br>"
                   f"≤{ESIK_DK} dk ulaşma olasılığı: "
                   f"%{100 * r['itf_esik_ici_olasilik']:.0f}<br>"
                   f"Araçla hiç ulaşılamama olasılığı: "
                   f"%{100 * r['itf_ulasilamaz_olasilik']:.1f} "
                   f"({r['erisim_noktasi_sayisi']} yol erişim noktası, "
                   f"{ERISIM_YARICAP_M} m içinde)<br>"
                   f"En yakın hastaneye: medyan {r['has_medyan_dk']} dk, "
                   f"p90 {r['has_p90_dk']} dk")
            folium.CircleMarker([r.geometry.y, r.geometry.x], radius=6,
                                color="#333", weight=1, fill=True, fill_opacity=0.9,
                                fill_color=renk_p90(r["itf_p90_dk"]),
                                popup=folium.Popup(pop, max_width=320),
                                tooltip=r["ad"]).add_to(fg)
        else:
            folium.CircleMarker([r.geometry.y, r.geometry.x], radius=5, color="#777",
                                weight=2, dash_array="3,3", fill=False,
                                tooltip=f"{r['ad']} (doğrulanmamış: "
                                        f"{r['dogrulama_notu']})").add_to(fg2)
    fg.add_to(m)
    fg2.add_to(m)

    # Tesisler
    ikon = {"itfaiye": ("red", "fire-extinguisher", "İtfaiye istasyonları"),
            "hastane": ("blue", "h-square", "Hastaneler"),
            "112_acil": ("orange", "ambulance", "112 acil yardım istasyonları"),
            "polis": ("darkblue", "shield", "Polis")}
    for tur, (renk, ik, ad) in ikon.items():
        fg = folium.FeatureGroup(name=ad, show=tur != "polis")
        for _, r in tesis[tesis["tur"] == tur].iterrows():
            folium.Marker([r.geometry.y, r.geometry.x], tooltip=r["ad"],
                          icon=folium.Icon(color=renk, icon=ik, prefix="fa")).add_to(fg)
        fg.add_to(m)

    # Ornek rotalar
    fg = folium.FeatureGroup(name="Örnek rotalar: en hızlı (mavi) / en güvenilir (mor)")
    for r in rotalar:
        folium.PolyLine(r["hizli_koord"], color="#2c7bb6", weight=5, opacity=0.8,
                        tooltip=f"En hızlı: {r['kaynak']} → {r['hedef']} | plan "
                                f"{r['hizli_sure_dk']} dk, açık kalma "
                                f"%{100 * r['hizli_acik_kalma']:.0f} | depremde ort "
                                f"{r.get('hizli_sim_ort_dk')} dk, kötü durum (p90) "
                                f"{r.get('hizli_sim_p90_dk')} dk").add_to(fg)
        folium.PolyLine(r["guvenli_koord"], color="#7b3294", weight=5, opacity=0.8,
                        dash_array="8,6",
                        tooltip=f"En güvenilir: {r['kaynak']} → {r['hedef']} | plan "
                                f"{r['guvenli_sure_dk']} dk, açık kalma "
                                f"%{100 * r['guvenli_acik_kalma']:.0f} | depremde ort "
                                f"{r.get('guvenli_sim_ort_dk')} dk, kötü durum (p90) "
                                f"{r.get('guvenli_sim_p90_dk')} dk").add_to(fg)
    fg.add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    lejant = f"""
    <div style="position:fixed;bottom:24px;left:12px;z-index:9999;background:white;
         padding:10px 12px;border:1px solid #999;border-radius:6px;font:12px sans-serif;
         max-width:300px;box-shadow:0 1px 4px rgba(0,0,0,.3)">
      <b>Kadıköy deprem sonrası erişilebilirlik</b>{(" + tsunami " + TSUNAMI_SENARYO) if TSUNAMI_SENARYO else ""}<br>
      İBB 7.5 Mw senaryosu · {n_senaryo} Monte Carlo senaryosu<br><br>
      <b>Toplanma alanı rengi</b> = itfaiyenin kötü durumda (p90) ulaşma süresi<br>
      <span style="color:#1a9850">●</span> ≤4 dk &nbsp;
      <span style="color:#fdae61">●</span> 4-7 dk &nbsp;
      <span style="color:#d73027">●</span> &gt;7 dk &nbsp;
      <span style="color:#000">●</span> araçla ulaşılamayabilir<br>
      <b>Yol rengi</b> = depremde kapanma olasılığı<br>
      <span style="color:#b2182b">━</span> &gt;%30 &nbsp;
      <span style="color:#ef8a62">━</span> %15-30 &nbsp;
      <span style="color:#2166ac">┅</span> 1. derece acil yol<br>
      <span style="color:#666">Model varsayımları: src/03_kadikoy_rota_analizi.py</span>
    </div>"""
    m.get_root().html.add_child(folium.Element(lejant))
    ORNEK.mkdir(exist_ok=True)
    yol = ORNEK / f"kadikoy_deprem_rota_haritasi{sonek()}.html"
    m.save(yol)
    log(f"   Harita: {yol.relative_to(PROJE)} ({yol.stat().st_size / 1e6:.1f} MB)")


def main():
    ap = argparse.ArgumentParser()
    # 09_monte_carlo_yakinsama: ortalamalar 300de kararli, ulasilamama ve en kotu
    # %5 icin en az 1.000 gerekiyor (5.000 senaryo ~1 dk)
    ap.add_argument("--senaryo", type=int, default=1000)
    ap.add_argument("--tohum", type=int, default=42)
    ap.add_argument("--tsunami", choices=["PIN", "LSBC", "LSY"], default=None,
                    help="tsunami senaryosu (06_tsunami_taskin.py ciktisi gerekir)")
    ap.add_argument("--cikti-eki", default="", help="cikti dosya adlarina ek")
    ap.add_argument("--cikti-dizini", default=None,
                    help="CSV'lerin yazilacagi dizin (proje kokune gore)")
    ap.add_argument("--hafif", action="store_true",
                    help="yalnizca erisim CSV'leri; harita, rota, kenar ciktisi yok")
    ap.add_argument("--lambda", dest="lam", type=float, default=LAMBDA_SN,
                    help="en guvenilir rota icin risk cezasi (sn)")
    args = ap.parse_args()
    global TSUNAMI_SENARYO
    TSUNAMI_SENARYO = args.tsunami

    dugum, kenar = yol_agini_hazirla()
    kenar = kenarlara_risk_ata(kenar)
    tesis, alan = tesisleri_bagla(dugum)

    k, idx = tekil_kenarlar(kenar, dugum)
    itf_kaynak = sorted({idx[d] for d in tesis.loc[tesis["tur"] == "itfaiye", "dugum"]})
    global KRITIK_KAYNAKLAR
    KRITIK_KAYNAKLAR = itf_kaynak
    has_kaynak = sorted({idx[d] for d in tesis.loc[tesis["tur"] == "hastane", "dugum"]})
    taban_itf, taban_has, itf, has = monte_carlo(k, len(dugum), itf_kaynak, has_kaynak,
                                                 args.senaryo, args.tohum)

    # --- Toplanma alani bazinda: yaricaptaki erisim noktalarinin EN IYISI ---
    adaylar = [np.array([idx[n] for n in l]) for l in alan["erisim_dugumleri"]]
    alan_erisim = alan.drop(columns="erisim_dugumleri").copy()
    for on, (t, d) in {"itf": (taban_itf, itf), "has": (taban_has, has)}.items():
        t_alan = np.array([t[a].min() for a in adaylar])
        d_alan = np.stack([d[:, a].min(axis=1) for a in adaylar], axis=1)
        for c, v in ozet(t_alan, d_alan, slice(None)).items():
            alan_erisim[f"{on}_{c}"] = v
    risk = gpd.read_file(PROC / "istanbul_mahalle_risk.geojson")
    kad = risk[risk["ilce"] == ILCE].copy()
    alan_erisim["mahalle_risk"] = alan_erisim["mahalle"].map(
        dict(zip(kad["mahalle"], kad["risk_skoru"])))
    cikti = PROJE / args.cikti_dizini if args.cikti_dizini else PROC
    cikti.mkdir(parents=True, exist_ok=True)
    ek = sonek() + args.cikti_eki
    alan_erisim.drop(columns="geometry").to_csv(cikti / f"kadikoy_toplanma_erisim{ek}.csv",
                                                index=False, encoding="utf-8-sig")

    # --- Mahalle bazinda (mahalledeki tum yol dugumlerinin ortalamasi) ---
    dn = gpd.sjoin(dugum[["geometry"]], kad[["mahalle", "geometry"]], how="inner",
                   predicate="within")
    for on, (t, d) in {"itf": (taban_itf, itf), "has": (taban_has, has)}.items():
        oz = ozet(t, d, dn.index.map(idx).to_numpy())
        for c, v in oz.items():
            dn[f"{on}_{c}"] = v
    kol = [c for c in dn.columns if c.startswith(("itf_", "has_"))]
    mah_oz = dn.replace(np.inf, np.nan).groupby("mahalle")[kol].mean().round(3)
    kad = kad.merge(mah_oz, left_on="mahalle", right_index=True, how="left")
    kad[["mahalle", "risk_skoru", "risk_sirasi_istanbul", "agir_hasar_orani",
         "can_kaybi_sayisi"] + kol].sort_values("risk_skoru", ascending=False).to_csv(
        cikti / f"kadikoy_mahalle_erisim{ek}.csv", index=False, encoding="utf-8-sig")
    if args.hafif:
        dog = alan_erisim[alan_erisim["dogrulandi"]]
        log(f"   Hafif mod: alanlarin ort. itfaiye p90 {dog['itf_p90_dk'].replace(np.inf, np.nan).mean():.2f} dk, "
            f"p90 > 7 dk olan %{100 * (dog['itf_p90_dk'] > 7).mean():.1f}")
        return

    # --- Kenar ciktisi (analiz genis agda yapildi; cikti/harita ilce + 700 m) ---
    ilceler = gpd.read_file(RAW / "osm" / "istanbul_ilceler.geojson")
    gorunum = ilceler[ilceler["ilce"] == ILCE].to_crs(UTM).buffer(
        HARITA_TAMPON_M).to_crs(4326).union_all()
    kenar_h = kenar[kenar.intersects(gorunum)]
    kenar_h[["u", "v", "name", "sinif", "length", "sure_sn", "mahalle", "acil_yol",
             "kopru", "p_enkaz", "tsunami_derinlik", "p_tsunami", "p_kapanma",
             "geometry"]].assign(
        name=kenar_h["name"].map(ilk_deger).astype(str)).to_file(
        PROC / f"kadikoy_yol_kapanma{sonek()}.geojson", driver="GeoJSON")

    H = rota_grafi(k, dugum, args.lam)
    log(f"   Risk cezasi LAMBDA = {args.lam:.0f} sn")
    rotalar = ornek_rotalar(H, dugum, alan_erisim, tesis)
    rota_simulasyonu(k, dugum, idx, rotalar, args.senaryo, args.tohum)
    pd.DataFrame([{k_: v for k_, v in r.items()
                   if not k_.endswith(("koord", "_yol", "dugum"))}
                  for r in rotalar]).to_csv(PROC / f"kadikoy_ornek_rotalar{sonek()}.csv",
                                            index=False, encoding="utf-8-sig")
    harita_olustur(kenar_h, kad, tesis, alan_erisim, rotalar, args.senaryo)

    # --- Ozet ---
    dog = alan_erisim[alan_erisim["dogrulandi"]]
    log("\n=== OZET ===")
    log(f"Dogrulanmis {len(dog)} toplanma alani icin itfaiye erisimi:")
    log(f"  normal kosulda <= {ESIK_DK} dk      : "
        f"%{100 * (dog['itf_taban_dk'] <= ESIK_DK).mean():.0f}")
    log(f"  depremde >= %90 olasilikla <= {ESIK_DK} dk: "
        f"%{100 * (dog['itf_esik_ici_olasilik'] >= 0.9).mean():.0f}")
    log(f"  depremde < %70 olasilikla <= {ESIK_DK} dk : "
        f"{(dog['itf_esik_ici_olasilik'] < 0.7).sum()} alan")
    log("\nMahalle bazinda (en riskliden):")
    for _, r in kad.sort_values("risk_skoru", ascending=False).iterrows():
        log(f"  {r['mahalle']:13s} risk={r['risk_skoru']:.2f}  itfaiye medyan "
            f"{r['itf_medyan_dk']:.1f} dk (normal {r['itf_taban_dk']:.1f}), "
            f"<= {ESIK_DK} dk %{100 * r['itf_esik_ici_olasilik']:.0f}  |  hastane "
            f"medyan {r['has_medyan_dk']:.1f} dk")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
