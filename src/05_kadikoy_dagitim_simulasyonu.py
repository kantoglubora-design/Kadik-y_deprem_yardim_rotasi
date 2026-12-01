# -*- coding: utf-8 -*-
"""
05 - OLAY BAZLI ITFAIYE DAGITIM SIMULASYONU (Kadikoy)

04'teki statik analiz "kac saatte biter?" sorusunu kaba bir oranla yanitliyordu.
Bu script zamani ve hareketi ekler:

Her tekrar (replikasyon) icin:
  1. Yollar 03'teki kapanma olasiliklariyla rastgele kapanir.
  2. Kurtarma gerektiren binalar uretilir (mahalle bazinda):
       cok agir hasarli  ~ Poisson(IBB beklenen sayisi)          -> oncelik 1
       agir hasarli      ~ Binom(IBB sayisi, AGIR_PAYI)           -> oncelik 2
     Her bina mahalledeki rastgele bir yol dugumune yerlesir; calisma suresi
     log-normal dagilimli (ortalama KURTARMA_SAAT).
  3. Ekipler istasyonlarinda baslar. Bir ekip bosaldiginda dagitim politikasina
     gore siradaki binaya gider (kapali yollari kullanmadan), calisir, oradan
     bir sonrakine gecer.
  4. Kayit: her binaya ILK ekibin varis zamani.

Karsilastirilanlar (ayni rastgele cekimlerle, adil kiyas):
  Politika : "en_yakin"     -> bos ekip en yakin bekleyen binaya
             "en_agir_once" -> once cok agir hasarlilar (en yakini), sonra digerleri
  Kapasite : "nobetci"            -> yalnizca deprem anindaki vardiya
             "izinli_cagrisi"     -> + IZINLI_SAAT'te izinli vardiya katilir
             "dis_takviye"        -> + DIS_TAKVIYE_SAAT'te DIS_TAKVIYE_EKIP ekip

Kapsam: Kadikoy mahallelerine hizmet eden istasyonlar ve bu istasyonlarin
TUM sorumluluk bolgesi (komsu ilcedeki mahalleler dahil; ekipler orayi da
karsilamak zorunda). Sonuclar Kadikoy icin ayrica raporlanir.

Ciktilar:
  data/processed/kadikoy_dagitim_ozet.csv
  data/processed/kadikoy_dagitim_mahalle.csv
  examples/kadikoy_dagitim_egrileri.png
  examples/kadikoy_dagitim_haritasi.html

Kullanim:
    python src/05_kadikoy_dagitim_simulasyonu.py              # 100 tekrar
    python src/05_kadikoy_dagitim_simulasyonu.py --tekrar 300 --tohum 7
"""

import argparse
import heapq
import importlib.util
import json
import sys
from pathlib import Path

import folium
import geopandas as gpd
import matplotlib
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parametreler import P, etkin_gecersiz_kilmalar  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
PROC = PROJE / "data" / "processed"
ORNEK = PROJE / "examples"
ILCE = "Kadıköy"
UTM = 32635

# -----------------------------------------------------------------
# VARSAYIMLAR - kaynak, gerekce, dusuk/orta/yuksek: data/parametreler.csv
# -----------------------------------------------------------------
KURTARMA_SAAT = P("KURTARMA_SAAT")     # bina basina ortalama calisma (saat)
KURTARMA_CV = P("KURTARMA_CV")         # calisma suresinin degisim katsayisi
CALISMA_SAAT_GUN = P("CALISMA_SAAT_GUN")  # gunde fiilen calisilan saat (dinlenme,
                                       # gece durdurma); takvim suresi x 24/bu
COK_AGIR_KURTARMA_PAYI = P("COK_AGIR_KURTARMA_PAYI")
SIM_SAAT = 240                         # simulasyon ufku (10 gun) - model ayari
IZINLI_SAAT = P("IZINLI_SAAT")         # izinli personelin goreve katilma zamani
IZINLI_CARPAN = P("IZINLI_CARPAN")     # izinliler katilinca ekip carpani
DIS_TAKVIYE_SAAT = P("DIS_TAKVIYE_SAAT")   # AFAD / il disi ekiplerin varisi
DIS_TAKVIYE_EKIP = int(P("DIS_TAKVIYE_EKIP"))  # istasyonlara esit dagitilir
ESIKLER_SAAT = [6, 24, 72]
# Kapali yol parcasi arac icin yoktur, ama kurtarma ekibi ekipmaniyla enkazin
# uzerinden YURUYEREK gecebilir (yavas). Bu olmadan tek erisimli sokaklardaki
# binalar "sonsuza kadar ulasilamaz" sayiliyordu.
ENKAZ_YURUME_HIZI_MS = P("ENKAZ_YURUME_HIZI_MS")

# Deniz yoluyla takviye. AFAD tahliye planinda (2025 basin haberleri) Kadikoy
# ve Bostanci deniz tahliyesi icin 6 ana iskele arasinda. Konumlar OSM'den:
#   Kadikoy (Besiktas) Iskelesi - way 45850306, Sehir Hatlari
#   Bostanci Iskelesi           - node 12606510007, Sehir Hatlari
# 2023 depremlerinde liman arka alanlarinda oturma erisimi kisitladi; iskele
# hasar olasiligi icin Kadikoy'e ozgu bir kaynak bulunamadi -> varsayim.
ISKELELER = {"Kadıköy İskelesi": (40.991737, 29.021583),
             "Bostancı İskelesi": (40.951563, 29.094256)}
ISKELE_KULLANILAMAZ_P = P("ISKELE_KULLANILAMAZ_P")   # her iskele icin bagimsiz
DENIZ_TAKVIYE_SAAT = DIS_TAKVIYE_SAAT   # karayolu takviyesiyle ayni saat:
                                        # yalnizca GIRIS NOKTASININ etkisi olculur

POLITIKALAR = ["en_yakin", "en_agir_once"]
KAPASITE_SENARYOLARI = ["nobetci", "izinli_cagrisi", "dis_takviye", "deniz_takviye"]
# Mahalle bazinda karsilastirilacak kombinasyonlar
MAHALLE_KOMBINASYONLARI = [("en_agir_once", "izinli_cagrisi"),
                           ("en_agir_once", "dis_takviye"),
                           ("en_agir_once", "deniz_takviye")]
# Mahalle haritasi icin: dis yardima guvenmeyen, ilcenin kendi imkanlariyla
# ulasilabilecek en iyi senaryo (dis_takviye her mahallede %100'e doyuyor)
REFERANS = ("en_agir_once", "izinli_cagrisi")
SONEK = ""   # --tsunami verilirse "_tsunami_PIN" vb.
KIRILGANLIK = "orta"


def log(msg):
    print(msg, flush=True)


def modul(dosya, ad):
    spec = importlib.util.spec_from_file_location(ad, PROJE / "src" / dosya)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# -----------------------------------------------------------------
# HAZIRLIK
# -----------------------------------------------------------------
rota_mod = None   # hazirla() sonrasi 03 modulu (kapanma_ornekle icin)


def hazirla(tsunami=None):
    global rota_mod
    rota = modul("03_kadikoy_rota_analizi.py", "rota")
    rota_mod = rota
    rota.TSUNAMI_SENARYO = tsunami      # yol kapanmalarina tsunami payi eklenir
    kap = modul("04_kadikoy_kapasite_analizi.py", "kap")

    meta = json.loads((RAW / "indirme_bilgisi.json").read_text(encoding="utf-8"))
    ilceler = gpd.read_file(RAW / "osm" / "istanbul_ilceler.geojson")
    kad = ilceler[ilceler["ilce"] == ILCE]
    ag_alani = kad.to_crs(UTM).buffer(meta["yol_agi"]["tampon_m"] - 200).to_crs(
        4326).union_all()

    log("1/4 - Istasyonlar, sorumluluk bolgeleri ve yol agi hazirlaniyor...")
    istasyon = kap.istasyon_kapasitesi(ag_alani)
    istasyon, mah = kap.sorumluluk_bolgeleri(rota, istasyon, ag_alani)
    istasyon, mah = kap.kapasite_tablosu(istasyon, mah)

    # Kadikoy'e hizmet eden istasyonlar ve onlarin tum (talebe dahil) bolgeleri
    hizmet = sorted(mah.loc[(mah["ilce"] == ILCE) & mah["talebe_dahil"],
                            "istasyon_i"].unique())
    istasyon = istasyon.loc[hizmet].copy()
    mah = mah[mah["talebe_dahil"] & mah["istasyon_i"].isin(hizmet)].copy()

    dugum, kenar = rota.yol_agini_hazirla()
    kenar = rota.kenarlara_risk_ata(kenar)
    k, idx = rota.tekil_kenarlar(kenar, dugum)

    dn = gpd.sjoin(dugum[["geometry"]], mah[["geometry"]], how="inner",
                   predicate="within")
    mah_dugum = {m: g.index.map(idx).to_numpy() for m, g in dn.groupby("index_right")}
    mah = mah[mah.index.isin(mah_dugum)]

    log(f"   {len(istasyon)} istasyon: " + ", ".join(
        f"{a} ({e:.1f} ekip)" for a, e in zip(istasyon["ad"], istasyon["ekip"])))
    log(f"   {len(mah)} mahalle (Kadikoy {int((mah['ilce'] == ILCE).sum())}), "
        f"beklenen talep: {mah['cok_agir_hasarli_bina_sayisi'].sum()} cok agir + "
        f"{kap.AGIR_PAYI:.0%} x {mah['agir_hasarli_bina_sayisi'].sum()} agir hasarli")
    return istasyon, mah, mah_dugum, k, idx, dugum, kap.AGIR_PAYI


# -----------------------------------------------------------------
# TEK TEKRAR
# -----------------------------------------------------------------
def olaylari_uret(rng, mah, mah_dugum, agir_payi):
    sig = np.sqrt(np.log(1 + KURTARMA_CV ** 2))
    mu = np.log(KURTARMA_SAAT) - sig ** 2 / 2
    dugumler, oncelik, mahalle = [], [], []
    for mi, r in mah.iterrows():
        # HASAR_CARPANI: dogrulama testi (yuksek hasar senaryosu); normalde 1
        h = rota_mod.HASAR_CARPANI if rota_mod is not None else 1.0
        n1 = rng.binomial(rng.poisson(r["cok_agir_hasarli_bina_sayisi"] * h),
                          COK_AGIR_KURTARMA_PAYI)
        n2 = rng.binomial(int(round(r["agir_hasarli_bina_sayisi"] * h)), agir_payi)
        n = n1 + n2
        if n == 0:
            continue
        dugumler.append(rng.choice(mah_dugum[mi], size=n))
        oncelik.append(np.r_[np.ones(n1, int), np.full(n2, 2)])
        mahalle.append(np.full(n, mi))
    dugum = np.concatenate(dugumler)
    return {"dugum": dugum, "oncelik": np.concatenate(oncelik),
            "mahalle": np.concatenate(mahalle),
            # takvim suresi: gunde CALISMA_SAAT_GUN saat calisilabilir
            "servis": rng.lognormal(mu, sig, size=len(dugum)) * 24 / CALISMA_SAAT_GUN,
            "kaynak": np.zeros(len(dugum), int)}          # 0 = deprem, 1 = tsunami


def tsunami_hazirla(ts, senaryo, mah, mah_dugum, dugum, idx):
    """Tsunami bina hasari icin: mahalle -> (temas eden bina, derinlik dizisi,
    taskindaki yol dugumleri, deprem agir hasar orani)."""
    temas = ts.tsunami_bina_tablosu(senaryo)
    derin = ts.mahalle_derinlikleri(senaryo)
    xy = dugum.geometry
    with __import__("rasterio").open(ts.derinlik_yolu(senaryo)) as src:
        d_dugum = np.nan_to_num(np.array([v[0] for v in src.sample(zip(xy.x, xy.y))],
                                         float))
    hazir = {}
    for mi, r in mah[mah["ilce"] == ILCE].iterrows():
        ad = r["mahalle"]
        if ad not in temas or ad not in derin or mi not in mah_dugum:
            continue
        dd = mah_dugum[mi]
        islak = dd[d_dugum[dd] > 0]
        if islak.size == 0:
            # Taskin poligonu yol dugumune denk gelmiyorsa: en dusuk kotlu kisim yerine
            # mahalledeki dugumlerden rastgele (nadir; kucuk taskin alanlari)
            islak = dd
        hazir[mi] = {"temas": int(temas[ad]), "derinlik": derin[ad], "dugum": islak,
                     "q": float(r["agir_hasar_orani"])}
    toplam = sum(v["temas"] for v in hazir.values())
    log(f"   Tsunami bina hasari: {len(hazir)} mahalle, {toplam} bina suyla temas "
        f"(kirilganlik: {KIRILGANLIK})")
    return hazir


def tsunami_olaylari_ekle(rng, olay, hazir, ts, agir_payi):
    """Suyla temas eden her bina icin derinlik cek, kirilganliga gore yikilma
    (oncelik 1) / agir hasar (oncelik 2, agir_payi kadari kurtarma ister) uret.
    Depremde zaten agir hasar gormus binalar (q) cift sayilmaz."""
    sig = np.sqrt(np.log(1 + KURTARMA_CV ** 2))
    mu = np.log(KURTARMA_SAAT) - sig ** 2 / 2
    ekle = {"dugum": [], "oncelik": [], "mahalle": []}
    for mi, h in hazir.items():
        n = h["temas"]
        d = rng.choice(h["derinlik"], size=n)
        pc, pm = ts.bina_hasar_olasiliklari(d, KIRILGANLIK)
        u = rng.random(n)
        cokme = u < pc * (1 - h["q"])
        yik = cokme & (rng.random(n) < COK_AGIR_KURTARMA_PAYI)
        agir = (~cokme) & (u < pm * (1 - h["q"])) & (rng.random(n) < agir_payi)
        k = int(yik.sum() + agir.sum())
        if k == 0:
            continue
        ekle["dugum"].append(rng.choice(h["dugum"], size=k))
        ekle["oncelik"].append(np.r_[np.ones(int(yik.sum()), int),
                                     np.full(int(agir.sum()), 2)])
        ekle["mahalle"].append(np.full(k, mi))
    if not ekle["dugum"]:
        return olay
    n_yeni = sum(len(x) for x in ekle["dugum"])
    return {"dugum": np.r_[olay["dugum"], np.concatenate(ekle["dugum"])],
            "oncelik": np.r_[olay["oncelik"], np.concatenate(ekle["oncelik"])],
            "mahalle": np.r_[olay["mahalle"], np.concatenate(ekle["mahalle"])],
            "servis": np.r_[olay["servis"], rng.lognormal(mu, sig, size=n_yeni)
                            * 24 / CALISMA_SAAT_GUN],
            "kaynak": np.r_[olay["kaynak"], np.ones(n_yeni, int)]}


def ekip_sayilari(rng, istasyon):
    """Kesirli ekip sayisini olasiliksal yuvarla (5.1 -> %90 5, %10 6)."""
    e = istasyon["ekip"].to_numpy()
    return (np.floor(e) + (rng.random(len(e)) < e - np.floor(e))).astype(int)


def simule_et(olay, D_satir, D, ist_dugum, ekipler, politika, kapasite,
              acik_iskele_dugum=()):
    """Olay listesi uzerinde bir politika + kapasite senaryosu kosar.
    D: (benzersiz olay dugumu x tum dugumler) seyahat suresi (sn)."""
    n = len(olay["dugum"])
    varis = np.full(n, np.inf)
    bekliyor = np.ones(n, bool)
    satir = D_satir                       # olay -> D satiri
    sira = 0
    yigin = []

    def ekle(t, dugum_i, adet):
        nonlocal sira
        for _ in range(int(adet)):
            heapq.heappush(yigin, (t, sira, dugum_i))
            sira += 1

    for d, e in zip(ist_dugum, ekipler):
        ekle(0.0, d, e)
    if kapasite in ("izinli_cagrisi", "dis_takviye", "deniz_takviye"):
        for d, e in zip(ist_dugum, ekipler):
            ekle(IZINLI_SAAT, d, round(e * (IZINLI_CARPAN - 1)))

    def dagit(noktalar, saat):
        pay = np.full(len(noktalar), DIS_TAKVIYE_EKIP // len(noktalar))
        pay[: DIS_TAKVIYE_EKIP % len(noktalar)] += 1
        for d, e in zip(noktalar, pay):
            ekle(saat, d, e)

    if kapasite == "dis_takviye":
        dagit(ist_dugum, DIS_TAKVIYE_SAAT)          # karayoluyla istasyonlara
    elif kapasite == "deniz_takviye":
        if len(acik_iskele_dugum):
            dagit(list(acik_iskele_dugum), DENIZ_TAKVIYE_SAAT)   # acik iskelelere
        else:
            dagit(ist_dugum, DIS_TAKVIYE_SAAT)      # iki iskele de kapali -> karayolu

    oncelik = olay["oncelik"]
    while yigin:
        t, _, konum = heapq.heappop(yigin)
        if t > SIM_SAAT or not bekliyor.any():
            break
        aday = np.flatnonzero(bekliyor)
        sure = D[satir[aday], konum] / 3600
        ok = np.isfinite(sure)
        if not ok.any():
            continue          # bu ekip kapali yollar yuzunden hicbir binaya gidemiyor
        aday, sure = aday[ok], sure[ok]
        if politika == "en_agir_once":
            en_ust = oncelik[aday].min()
            m = oncelik[aday] == en_ust
            aday, sure = aday[m], sure[m]
        j = int(np.argmin(sure))
        hedef = aday[j]
        varis[hedef] = t + sure[j]
        bekliyor[hedef] = False
        heapq.heappush(yigin, (varis[hedef] + olay["servis"][hedef], sira,
                               olay["dugum"][hedef]))
        sira += 1
    return varis


# -----------------------------------------------------------------
# ANA DONGU
# -----------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tekrar", type=int, default=100)
    ap.add_argument("--tohum", type=int, default=2026)
    ap.add_argument("--tsunami", choices=["PIN", "LSBC", "LSY"], default=None,
                    help="tsunami senaryosu (06_tsunami_taskin.py ciktisi gerekir)")
    ap.add_argument("--tsunami-bina-yok", action="store_true",
                    help="tsunaminin bina hasarini (ek kurtarma talebi) ekleme; "
                         "yalnizca yol ve iskele etkisi")
    ap.add_argument("--sadece", default=None,
                    help="yalnizca bu kombinasyonlar, orn. 'izinli_cagrisi:en_agir_once,"
                         "dis_takviye:en_agir_once' (duyarlilik analizi icin)")
    ap.add_argument("--cikti-eki", default="", help="cikti dosya adlarina ek")
    ap.add_argument("--cikti-dizini", default=None,
                    help="ozet CSV'nin yazilacagi dizin (proje kokune gore)")
    ap.add_argument("--hafif", action="store_true",
                    help="grafik, harita ve mahalle tablolari uretme (hizli)")
    ap.add_argument("--kirilganlik", choices=["dusuk", "orta", "yuksek"],
                    default="orta", help="tsunami bina kirilganlik duzeyi")
    args = ap.parse_args()
    global SONEK, KIRILGANLIK
    KIRILGANLIK = args.kirilganlik
    tsu_bina = bool(args.tsunami) and not args.tsunami_bina_yok
    SONEK = ""
    if args.tsunami:
        SONEK = f"_tsunami_{args.tsunami}"
        if tsu_bina:
            SONEK += "_bina" + ("" if KIRILGANLIK == "orta" else f"_{KIRILGANLIK}")

    istasyon, mah, mah_dugum, k, idx, dugum, agir_payi = hazirla(args.tsunami)
    ist_dugum = istasyon["dugum"].map(idx).to_numpy()
    rota_mod.KRITIK_KAYNAKLAR = sorted(set(ist_dugum.tolist()))
    tsu_hazir, ts_mod = None, None
    if tsu_bina:
        ts_mod = modul("06_tsunami_taskin.py", "tsunami_bina")
        tsu_hazir = tsunami_hazirla(ts_mod, args.tsunami, mah, mah_dugum, dugum, idx)
    # Tsunami olaylari ayri bir rastgele akistan: deprem cekimleri tsunamisiz
    # kosuyla birebir ayni kalir (adil karsilastirma)
    rng_tsu = np.random.default_rng(args.tohum + 7)
    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    w = k["sure_sn"].to_numpy() + 0.01
    w_yaya = k["length"].to_numpy() / ENKAZ_YURUME_HIZI_MS + 0.01
    p = k["p_kapanma"].to_numpy()
    kadikoy_mi = set(mah.index[mah["ilce"] == ILCE])
    saat_izgara = np.arange(0, SIM_SAAT + 1, 1)

    # Iskeleleri en yakin yol dugumune bagla
    iskele_ad = list(ISKELELER)
    pts = gpd.GeoSeries(gpd.points_from_xy([v[1] for v in ISKELELER.values()],
                                           [v[0] for v in ISKELELER.values()]),
                        crs=4326).to_crs(UTM)
    dxy = dugum.to_crs(UTM).geometry
    from scipy.spatial import cKDTree
    mesafe, j = cKDTree(np.c_[dxy.x, dxy.y]).query(np.c_[pts.x, pts.y])
    iskele_dugum = np.asarray(j)
    for ad, m_ in zip(iskele_ad, mesafe):
        log(f"   {ad}: en yakin yol dugumu {m_:.0f} m")
    # Iskele kullanilamama olasiligi: temel deprem hasari + (varsa) tsunami
    p_iskele = np.full(len(iskele_ad), ISKELE_KULLANILAMAZ_P)
    if args.tsunami:
        ts = modul("06_tsunami_taskin.py", "tsunami")
        isk_gdf = gpd.GeoDataFrame(geometry=pts.to_crs(4326), crs=4326)
        d_isk = ts.nokta_derinligi(isk_gdf, ts.derinlik_yolu(args.tsunami),
                                   ts.ISKELE_YARICAP_M)
        p_tsu = ts.iskele_hasar_olasiligi(d_isk)
        p_iskele = 1 - (1 - p_iskele) * (1 - p_tsu)
    for ad, p_ in zip(iskele_ad, p_iskele):
        log(f"   {ad}: kullanilamama olasiligi %{100 * p_:.0f}")
    # Iskele hasari ayri bir rastgele akistan: onceki senaryolarin sonuclari degismez
    rng_iskele = np.random.default_rng(args.tohum + 99)

    kombinasyonlar = [(pol, kap) for kap in KAPASITE_SENARYOLARI for pol in POLITIKALAR]
    if args.sadece:
        istenen = {tuple(x.split(":")) for x in args.sadece.split(",")}
        kombinasyonlar = [(pol, kap) for pol, kap in kombinasyonlar
                          if (kap, pol) in istenen]
    fark = etkin_gecersiz_kilmalar()
    if fark:
        log(f"   Orta degerden farkli parametreler: {fark}")
    kayit = {c: [] for c in kombinasyonlar}
    egriler = {c: {"cok_agir": [], "tumu": []} for c in kombinasyonlar}
    mah_kayit = []

    log(f"2/4 - Simulasyon: {args.tekrar} tekrar x {len(kombinasyonlar)} kombinasyon...")
    rng = np.random.default_rng(args.tohum)
    for r in range(args.tekrar):
        acik = rota_mod.kapanma_ornekle(rng, k)
        # Kapali kenar: aracla degil, enkaz uzerinden yaya hiziyla gecilir
        M = csr_matrix((np.where(acik, w, w_yaya), (a, b)),
                       shape=(len(dugum), len(dugum)))
        olay = olaylari_uret(rng, mah, mah_dugum, agir_payi)
        if tsu_hazir:
            olay = tsunami_olaylari_ekle(rng_tsu, olay, tsu_hazir, ts_mod, agir_payi)
        benzersiz, satir = np.unique(olay["dugum"], return_inverse=True)
        D = dijkstra(M, directed=False, indices=benzersiz)
        ekipler = ekip_sayilari(rng, istasyon)
        kad = np.isin(olay["mahalle"], list(kadikoy_mi))
        cok = olay["oncelik"] == 1
        iskele_acik = rng_iskele.random(len(iskele_ad)) >= p_iskele
        acik_ad = "+".join(a.split()[0] for a, o in zip(iskele_ad, iskele_acik) if o) \
            or "ikisi_kapali"

        for c in kombinasyonlar:
            v = simule_et(olay, satir, D, ist_dugum, ekipler, *c,
                          acik_iskele_dugum=iskele_dugum[iskele_acik])
            vk = v[kad]
            satir_ozet = {"tekrar": r, "politika": c[0], "kapasite": c[1],
                          "olay_tumu": len(v), "olay_kadikoy": int(kad.sum()),
                          "ekip_baslangic": int(ekipler.sum()),
                          "olay_tsunami": int((olay["kaynak"] == 1).sum()),
                          "acik_iskele": acik_ad}
            tsu = olay["kaynak"] == 1
            gruplar = [("kadikoy", kad), ("kadikoy_cok_agir", kad & cok),
                       ("kadikoy_agir", kad & ~cok)]
            if tsu_hazir:
                gruplar += [("kadikoy_deprem_cok_agir", kad & cok & ~tsu),
                            ("kadikoy_tsunami_cok_agir", kad & cok & tsu)]
            for etiket, maske in gruplar:
                vv = v[maske]
                if vv.size == 0:      # bu tekrarda o turden olay yok -> ortalamaya katma
                    for e in ESIKLER_SAAT:
                        satir_ozet[f"{etiket}_{e}s_oran"] = np.nan
                    satir_ozet[f"{etiket}_medyan_saat"] = np.nan
                    satir_ozet[f"{etiket}_ulasilamaz"] = np.nan
                    continue
                for e in ESIKLER_SAAT:
                    satir_ozet[f"{etiket}_{e}s_oran"] = float((vv <= e).mean())
                satir_ozet[f"{etiket}_medyan_saat"] = float(np.median(vv))
                satir_ozet[f"{etiket}_ulasilamaz"] = float(np.isinf(vv).mean())
            kayit[c].append(satir_ozet)
            egriler[c]["cok_agir"].append((v[kad & cok][:, None] <= saat_izgara).mean(0))
            egriler[c]["tumu"].append((vk[:, None] <= saat_izgara).mean(0))
            if c in MAHALLE_KOMBINASYONLARI:
                for mi in kadikoy_mi:
                    mm = (olay["mahalle"] == mi) & cok
                    if mm.any():
                        mah_kayit.append({"mahalle_i": mi, "kombinasyon": c[1],
                                          "acik_iskele": acik_ad,
                                          "cok_agir_72s": float((v[mm] <= 72).mean()),
                                          "cok_agir_medyan": float(np.median(v[mm]))})
        if (r + 1) % 20 == 0:
            log(f"   {r + 1}/{args.tekrar} tekrar")

    # --- Ozet ---
    log("3/4 - Sonuclar ozetleniyor...")
    tum = pd.DataFrame([s for c in kombinasyonlar for s in kayit[c]])
    metrikler = [c for c in tum.columns if c.startswith("kadikoy")]
    def kotu5(s):
        """En dusuk %5 tekrarin ortalamasi (orana dayali metriklerde en kotu durum)."""
        s = s.dropna()
        return s[s <= s.quantile(0.05)].mean() if len(s) else np.nan
    ozet = tum.groupby(["kapasite", "politika"], sort=False)[metrikler].agg(
        ["mean", lambda s: s.quantile(0.05), lambda s: s.quantile(0.95), "std", "count",
         kotu5])
    ozet.columns = [f"{m}_{s}" for m, s in
                    [(m, {"mean": "ort", "<lambda_0>": "p05", "<lambda_1>": "p95",
                          "std": "std", "count": "n", "kotu5": "kotu5"}[s])
                     for m, s in ozet.columns]]
    cikti_dizini = PROJE / args.cikti_dizini if args.cikti_dizini else PROC
    cikti_dizini.mkdir(parents=True, exist_ok=True)
    ozet.round(4).to_csv(cikti_dizini / f"kadikoy_dagitim_ozet{SONEK}{args.cikti_eki}.csv",
                         encoding="utf-8-sig")
    if args.hafif:
        for (kap, pol), s in ozet.iterrows():
            log(f"  {kap:15s} {pol:13s} | cok agir 72s %{100 * s['kadikoy_cok_agir_72s_oran_ort']:.1f}"
                f" | medyan {s['kadikoy_cok_agir_medyan_saat_ort']:.1f} sa | tum 72s "
                f"%{100 * s['kadikoy_72s_oran_ort']:.1f}")
        return

    mkd = pd.DataFrame(mah_kayit)
    mk = mkd[mkd["kombinasyon"] == REFERANS[1]].groupby("mahalle_i")[
        ["cok_agir_72s", "cok_agir_medyan"]].mean()
    mah_sonuc = mah.loc[mk.index, ["mahalle", "risk_skoru", "istasyon",
                                   "cok_agir_hasarli_bina_sayisi", "geometry"]].join(mk)
    # Mahalle x senaryo: cok agir hasarlilara medyan ilk ulasma (saat)
    pivot = mkd.pivot_table(index="mahalle_i", columns="kombinasyon",
                            values="cok_agir_medyan", aggfunc="mean")
    pivot.columns = [f"medyan_saat_{c}" for c in pivot.columns]
    mah_sonuc = mah_sonuc.join(pivot)
    mah_sonuc.drop(columns="geometry").sort_values(
        f"medyan_saat_{REFERANS[1]}", ascending=False).round(3).to_csv(
        PROC / f"kadikoy_dagitim_mahalle{SONEK}.csv", index=False, encoding="utf-8-sig")

    log("4/4 - Grafik ve harita olusturuluyor...")
    grafik(egriler, saat_izgara, tum)
    harita(mah_sonuc)

    log(f"\n=== KADIKOY ({args.tekrar} tekrar ortalamasi; parantez: %5-%95 araligi) ===")
    log(f"Tekrar basina olay: Kadikoy ort {tum['olay_kadikoy'].mean():.0f}, "
        f"tum bolge {tum['olay_tumu'].mean():.0f}; baslangic ekip "
        f"{tum['ekip_baslangic'].mean():.1f}")
    for (kap, pol), s in ozet.iterrows():
        def f(m):
            return (f"%{100 * s[m + '_ort']:.0f} "
                    f"({100 * s[m + '_p05']:.0f}-{100 * s[m + '_p95']:.0f})")
        log(f"  {kap:15s} {pol:13s} | cok agir: 24s {f('kadikoy_cok_agir_24s_oran')}, "
            f"72s {f('kadikoy_cok_agir_72s_oran')} | tum binalar 72s "
            f"{f('kadikoy_72s_oran')} | cok agir medyan "
            f"{s['kadikoy_cok_agir_medyan_saat_ort']:.0f} s")
    log(f"\nReferans ({REFERANS[0]}, {REFERANS[1]}) - cok agir hasarlilara ilk ulasma "
        f"suresi en uzun mahalleler:")
    for _, r in mah_sonuc.sort_values("cok_agir_medyan", ascending=False).head(8).iterrows():
        log(f"  {r['mahalle']:13s} %{100 * r['cok_agir_72s']:.0f}  (medyan "
            f"{r['cok_agir_medyan']:.0f} saat, istasyon: {r['istasyon']})")
    deniz_karsilastirma(tum, mah_sonuc, mkd)


def deniz_karsilastirma(tum, mah_sonuc, mkd):
    """Ayni tekrarlarda: dis takviye karayoluyla istasyonlara mi, denizden
    iskelelere mi gelsin? Iskele durumuna gore kirilim."""
    pol = "en_agir_once"
    m = ["kadikoy_cok_agir_24s_oran", "kadikoy_cok_agir_medyan_saat",
         "kadikoy_agir_72s_oran", "kadikoy_72s_oran"]
    kara = tum[(tum["kapasite"] == "dis_takviye") & (tum["politika"] == pol)]
    deniz = tum[(tum["kapasite"] == "deniz_takviye") & (tum["politika"] == pol)]
    j = deniz.merge(kara, on="tekrar", suffixes=("_deniz", "_kara"))
    log(f"\n=== DENIZ vs KARAYOLU TAKVIYESI ({pol}, {DIS_TAKVIYE_EKIP} ekip, "
        f"{DIS_TAKVIYE_SAAT}. saat; iskele kullanilamaz olasiligi "
        f"%{100 * ISKELE_KULLANILAMAZ_P:.0f}) ===")
    log(f"  {'iskele durumu':22s} {'tekrar':>6s} | cok agir 24s | cok agir medyan (s) | "
        f"agir 72s | tumu 72s   (deniz / kara)")
    gruplar = [("tumu", j)] + [(g, d) for g, d in j.groupby("acik_iskele_deniz")]
    for ad, d in gruplar:
        def iki(k, yuzde=True):
            a, b = d[f"{k}_deniz"].mean(), d[f"{k}_kara"].mean()
            return f"%{100 * a:.0f} / %{100 * b:.0f}" if yuzde else f"{a:.0f} / {b:.0f}"
        log(f"  {ad:22s} {len(d):6d} | {iki(m[0]):>12s} | {iki(m[1], False):>19s} | "
            f"{iki(m[2]):>8s} | {iki(m[3])}")
    d = mah_sonuc.set_index("mahalle")
    if {"medyan_saat_dis_takviye", "medyan_saat_deniz_takviye"} <= set(d.columns):
        fark = (d["medyan_saat_deniz_takviye"] - d["medyan_saat_dis_takviye"]).sort_values()
        log("  Mahalle bazinda cok agir hasarlilara medyan ilk ulasma (saat), "
            "deniz - kara (negatif = deniz daha iyi):")
        for ad, f in list(fark.items())[:5] + list(fark.items())[-3:]:
            log(f"    {ad:13s} {f:+5.1f}  (kara {d.at[ad, 'medyan_saat_dis_takviye']:.0f}"
                f" -> deniz {d.at[ad, 'medyan_saat_deniz_takviye']:.0f})")
    j.to_csv(PROC / f"kadikoy_deniz_karayolu_karsilastirma{SONEK}.csv", index=False,
             encoding="utf-8-sig")


# -----------------------------------------------------------------
# CIKTILAR
# -----------------------------------------------------------------
ETIKET = {"nobetci": "Yalnızca nöbetçi vardiya",
          "izinli_cagrisi": f"+ izinli personel ({IZINLI_SAAT}. saat)",
          "dis_takviye": f"+ {DIS_TAKVIYE_EKIP} dış ekip karayoluyla ({DIS_TAKVIYE_SAAT}. sa)",
          "deniz_takviye": f"+ {DIS_TAKVIYE_EKIP} dış ekip denizden ({DENIZ_TAKVIYE_SAAT}. sa)"}
RENK = {"nobetci": "#d7301f", "izinli_cagrisi": "#fc8d59", "dis_takviye": "#1a9850",
        "deniz_takviye": "#2166ac"}
CIZGI = {"en_yakin": "--", "en_agir_once": "-"}


def grafik(egriler, saat, tum):
    fig, eksen = plt.subplots(1, 2, figsize=(13, 5), sharey=True)
    for ax, tur, baslik in ((eksen[0], "cok_agir", "Çok ağır hasarlı binalar"),
                            (eksen[1], "tumu", "Kurtarma gereken tüm binalar")):
        for (pol, kap), e in egriler.items():
            ort = np.mean(e[tur], axis=0) * 100
            ax.plot(saat, ort, CIZGI[pol], color=RENK[kap], lw=2,
                    label=f"{ETIKET[kap]} · "
                          f"{'en ağır önce' if pol == 'en_agir_once' else 'en yakın önce'}")
        ax.axvline(72, color="#555", lw=1, ls=":")
        ax.text(73, 3, "72. saat", color="#555", fontsize=9)
        ax.set_title(f"Kadıköy – {baslik}", fontsize=12)
        ax.set_xlabel("Depremden sonra geçen süre (saat)")
        ax.set_xlim(0, SIM_SAAT)
        ax.set_ylim(0, 100)
        ax.grid(alpha=0.3)
    eksen[0].set_ylabel("İlk ekibin ulaştığı bina oranı (%)")
    eksen[1].legend(fontsize=8, loc="lower right")
    n = tum["tekrar"].nunique()
    fig.suptitle(f"İtfaiye dağıtım simülasyonu{' · TSUNAMİ ' + SONEK.split('_')[-1] if SONEK else ''}"
                 f" · {n} tekrar ortalaması · "
                 f"bina başı ort. {KURTARMA_SAAT:.0f} saat çalışma", fontsize=11)
    fig.tight_layout()
    yol = ORNEK / f"kadikoy_dagitim_egrileri{SONEK}.png"
    fig.savefig(yol, dpi=130)
    plt.close(fig)
    log(f"   Grafik: {yol.relative_to(PROJE)}")


def harita(mah_sonuc):
    g = gpd.GeoDataFrame(mah_sonuc, geometry="geometry", crs=4326)
    merkez = g.union_all().centroid
    m = folium.Map(location=[merkez.y, merkez.x], zoom_start=14, tiles="OpenStreetMap")

    def renk(saat):
        return "#1a9850" if saat <= 24 else "#fee08b" if saat <= 36 else \
            "#fc8d59" if saat <= 48 else "#d73027"

    for _, r in g.iterrows():
        tip = (f"<b>{r['mahalle']}</b><br>Çok ağır hasarlı bina (beklenen): "
               f"{r['cok_agir_hasarli_bina_sayisi']}<br>Medyan ilk ulaşma: "
               f"<b>{r['cok_agir_medyan']:.0f} saat</b><br>72 saatte ilk ekibin ulaştığı: "
               f"%{100 * r['cok_agir_72s']:.0f}<br>Sorumlu istasyon: {r['istasyon']}")
        folium.GeoJson(r.geometry.__geo_interface__, tooltip=folium.Tooltip(tip),
                       style_function=lambda _, c=renk(r["cok_agir_medyan"]): {
                           "fillColor": c, "color": "#444", "weight": 1,
                           "fillOpacity": 0.6}).add_to(m)
    lejant = f"""
    <div style="position:fixed;bottom:24px;left:12px;z-index:9999;background:white;
         padding:10px 12px;border:1px solid #999;border-radius:6px;font:12px sans-serif;
         max-width:290px;box-shadow:0 1px 4px rgba(0,0,0,.3)">
      <b>Çok ağır hasarlı binalara ilk ekibin medyan ulaşma süresi</b><br>
      Senaryo: en ağır hasarlı önce + izinli personel ({IZINLI_SAAT}. saat),
      dış yardım yok<br>
      <span style="color:#1a9850">■</span> ≤24 sa
      <span style="color:#fee08b">■</span> 24-36 sa
      <span style="color:#fc8d59">■</span> 36-48 sa
      <span style="color:#d73027">■</span> &gt;48 sa<br>
      <span style="color:#666">src/05_kadikoy_dagitim_simulasyonu.py</span>
    </div>"""
    m.get_root().html.add_child(folium.Element(lejant))
    yol = ORNEK / f"kadikoy_dagitim_haritasi{SONEK}.html"
    m.save(yol)
    log(f"   Harita: {yol.relative_to(PROJE)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
