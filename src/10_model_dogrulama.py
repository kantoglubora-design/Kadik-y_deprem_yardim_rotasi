# -*- coding: utf-8 -*-
"""
10 - MODEL DOGRULAMASI

Kadikoy icin deprem sonrasi gozlenmis yol kapanmasi ya da kurtarma verisi
yok; dogrudan "tahmin vs gercek" dogrulamasi bu yuzden mumkun degil. Bunun
yerine uc tamamlayici yaklasim (model degerlendirme literaturundeki
dogrulama / verification / pattern-oriented validation ayrimi):

A) Stres testleri (yerel duyarlilik, hedefli degisiklikler)
   - Yol kapanma olasiligi her yol parcasi icin +5 yuzde puan
   - Itfaiye ekip sayisi x2 (ve x0.5)
   - Bina basina kurtarma suresi 3 saat ve 9 saat (orta 6)
   Her biri icin sonuc degisimi ve esneklik (cikti % degisimi / girdi % degisimi).
   Beklenen yon ve buyukluk saglanmali (ornegin ekip x2 -> kapsama artmali,
   kurtarma suresi x1.5 -> belirgin dusmeli).

B) Senaryo karsilastirmasi (ayni deprem, farkli kapanma mekanizmalari)
   - Normal yol agi (kapanma yok)                     : alt sinir
   - Model: risk bazli bagimsiz kapanma               : temel
   - Rastgele kapanma (ayni beklenen sayi, esit olas.)  : risk bilgisinin degeri
   - Mahalle bazinda kumelenmis hasar                 : mekansal korelasyon
   - Kritik yollarin kapanmasi (hedefli)               : en kotu durum
   - Yuksek hasar (bina hasari x2)                     : siddet
   Beklenen siralama: normal < rastgele ~ model < kumelenmis < kritik (dakika
   olceginde); yuksek hasar kapasite sonucunu en cok kotulestirmeli.

C) Gercek olaylarla oruntu kontrolu (pattern-oriented validation, Grimm vd.
   2005): model baska yerlerde gozlenen oruntuleri, oranin hasar duzeyi
   verildiginde uretebiliyor mu?
   C1 Kobe 1995 (Ieda vd.): yol tikanmasi yikilma orani ile artar, yol
      genisligi ile azalir; en agir bolgelerde sokak baglantilarinin ~yarisi tikali.
   C2 Antakya 2023 (Awan vd. 2024): 126 olay noktasinin 101'inde (%80) acil
      rotasi depremden sonra degisti. Model ayni orani hangi hasar duzeyinde uretiyor?
   C3 Kurtarma zamanlamasi: Haiti 2010 medyan cikarma 2.1 gun; Ermenistan 1988'de
      canli kurtarilanlarin %89'u ilk 24 saatte (cogu yakinlar / komsular);
      Marmara 1999 ortalama mahsur kalma 6.7 +- 5.7 saat.

Ciktilar: data/processed/dogrulama/*.csv, examples/model_dogrulama.png

Kullanim:
    python src/10_model_dogrulama.py                  # ~30-40 dk (paralel)
    python src/10_model_dogrulama.py --is 4 --tekrar 300 --senaryo 1000
    python src/10_model_dogrulama.py --yalniz C       # yalnizca oruntu kontrolu
"""

import argparse
import importlib.util
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib
import matplotlib.ticker
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
SRC = PROJE / "src"
DIZIN_REL = "data/processed/dogrulama"
DIZIN = PROJE / DIZIN_REL
ORNEK = PROJE / "examples"
Z = 1.96

TEMEL = ("Temel (tüm parametreler orta)", "temel", {}, True)
# (etiket, dosya eki, ortam, 03 de kosulsun mu)
A_TESTLER = [
    TEMEL,
    ("Yol kapanma olasılığı +5 puan", "A_kapanma_ek", {"DEPREM_PARAMETRE": "KAPANMA_EK=0.05"}, True),
    ("Ekip sayısı ×2", "A_ekip_x2", {"DEPREM_PARAMETRE": "EKIP_CARPANI=2"}, False),
    ("Ekip sayısı ×0.5", "A_ekip_x05", {"DEPREM_PARAMETRE": "EKIP_CARPANI=0.5"}, False),
    ("Kurtarma süresi 3 saat", "A_kurtarma_3", {"DEPREM_PARAMETRE": "KURTARMA_SAAT=3"}, False),
    ("Kurtarma süresi 9 saat", "A_kurtarma_9", {"DEPREM_PARAMETRE": "KURTARMA_SAAT=9"}, False),
]
B_SENARYOLAR = [
    ("Normal yol ağı (kapanma yok)", "B_normal", {"DEPREM_KAPANMA_MODELI": "yok"}, True),
    ("Model: risk bazlı kapanma", "temel", {}, True),
    ("Rastgele kapanma (aynı sayı)", "B_rastgele", {"DEPREM_KAPANMA_MODELI": "rastgele"}, True),
    ("Mahalle bazında kümelenmiş hasar", "B_kumelenmis", {"DEPREM_KAPANMA_MODELI": "kumelenmis"}, True),
    ("Kritik yolların kapanması", "B_kritik", {"DEPREM_KAPANMA_MODELI": "kritik"}, True),
    ("Yüksek hasar (bina hasarı ×2)", "B_yuksek_hasar", {"DEPREM_PARAMETRE": "HASAR_CARPANI=2"}, True),
]
KOMBINASYONLAR = "izinli_cagrisi:en_agir_once,dis_takviye:en_agir_once"

# Literatur referans noktalari (C)
ANTAKYA_ROTA_DEGISIM = 101 / 126           # Awan vd. 2024
KAHRAMANMARAS_ROTA_DEGISIM = 28 / 35
HATAY_IL_YIKILAN_ORAN = 40_000 / (334_000 / 0.56)   # ACAPS 2023: 40 bin yikilan / il bina stoku
ANTAKYA_TESCILLI_YIKILAN = 131 / 250       # tescilli yapilar (koruma alani)
HAITI_MEDYAN_CIKARMA_SAAT = 2.1 * 24       # Macintyre vd. 2011 (Haiti 2010)
ERMENISTAN_ILK24 = 0.89                    # canli kurtarilanlarin ilk 24 saatte payi


def log(msg):
    print(msg, flush=True)


def modul(dosya, ad):
    spec = importlib.util.spec_from_file_location(ad, SRC / dosya)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SRC))
    spec.loader.exec_module(m)
    return m


# -----------------------------------------------------------------
# KOSU YONETIMI
# -----------------------------------------------------------------
def kos(betik, ek, ortam, argumanlar, yeniden):
    hedef = DIZIN / (("kadikoy_dagitim_ozet" if betik.startswith("05") else
                      "kadikoy_toplanma_erisim") + f"_{ek}.csv")
    if hedef.exists() and not yeniden:
        return hedef
    env = {k: v for k, v in os.environ.items()
           if k not in ("DEPREM_PARAMETRE", "DEPREM_DUZEY", "DEPREM_SENARYO",
                        "DEPREM_KAPANMA_MODELI")}
    env.update(ortam)
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-X", "utf8", str(SRC / betik), *argumanlar,
                        "--hafif", "--cikti-dizini", DIZIN_REL, "--cikti-eki", f"_{ek}"],
                       cwd=PROJE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0 or not hedef.exists():
        log(r.stdout[-1500:] + r.stderr[-2500:])
        raise SystemExit(f"Kosu basarisiz: {betik} {ek}")
    log(f"   tamam: {betik[:2]} {ek}")
    return hedef


def tum_kosular(n_senaryo, n_tekrar, is_sayisi, yeniden):
    isler = {}
    for etiket, ek, ortam, rota_da in A_TESTLER + B_SENARYOLAR:
        if rota_da:
            isler[("03", ek)] = ("03_kadikoy_rota_analizi.py", ek, ortam,
                                 ["--senaryo", str(n_senaryo)])
        isler[("05", ek)] = ("05_kadikoy_dagitim_simulasyonu.py", ek, ortam,
                             ["--tekrar", str(n_tekrar), "--sadece", KOMBINASYONLAR])
    log(f"   {len(isler)} kosu, {is_sayisi} paralel is")
    with ThreadPoolExecutor(max_workers=is_sayisi) as ex:
        gelecek = {k: ex.submit(kos, *v, yeniden) for k, v in isler.items()}
        return {k: f.result() for k, f in gelecek.items()}


# -----------------------------------------------------------------
# METRIKLER
# -----------------------------------------------------------------
def rota_metrikleri(yol):
    d = pd.read_csv(yol, encoding="utf-8-sig")
    d = d[d["dogrulandi"]]
    med = d["itf_medyan_dk"].replace(np.inf, np.nan)
    p90 = d["itf_p90_dk"].replace(np.inf, np.nan)
    return {"alan_medyan_ort_dk": med.mean(), "alan_p90_ort_dk": p90.mean(),
            "alan_p90_7dk_ustu": (d["itf_p90_dk"] > 7).mean(),
            "alan_p90_en_kotu_dk": p90.max(),
            "ulasilamaz_ort": d["itf_ulasilamaz_olasilik"].mean(),
            "hastane_p90_ort_dk": d["has_p90_dk"].replace(np.inf, np.nan).mean()}


def dagitim_metrikleri(yol):
    d = pd.read_csv(yol, encoding="utf-8-sig").set_index(["kapasite", "politika"])
    o = {}
    for kap, ad in (("izinli_cagrisi", "izinli"), ("dis_takviye", "dis")):
        r = d.loc[(kap, "en_agir_once")]
        m, s, n = (r["kadikoy_cok_agir_72s_oran_ort"], r["kadikoy_cok_agir_72s_oran_std"],
                   r["kadikoy_cok_agir_72s_oran_n"])
        o[f"{ad}_72s"] = m
        o[f"{ad}_72s_ga"] = Z * s / np.sqrt(n)
        o[f"{ad}_72s_kotu5"] = r["kadikoy_cok_agir_72s_oran_kotu5"]
        o[f"{ad}_medyan_saat"] = r["kadikoy_cok_agir_medyan_saat_ort"]
        o[f"{ad}_tum_72s"] = r["kadikoy_72s_oran_ort"]
    return o


def tablo(liste, sonuc):
    satir = []
    for etiket, ek, _, rota_da in liste:
        r = {"senaryo": etiket, "ek": ek}
        r.update(dagitim_metrikleri(sonuc[("05", ek)]))
        rr = sonuc.get(("03", ek)) or sonuc[("03", "temel")]
        r.update(rota_metrikleri(rr))
        r["rota_kosuldu"] = rota_da
        satir.append(r)
    return pd.DataFrame(satir)


def esneklik(a):
    """Cikti % degisimi / girdi % degisimi (temel = orta)."""
    t = a[a["ek"] == "temel"].iloc[0]
    girdi = {"A_kapanma_ek": 0.05 / 0.035,       # ortalama kenar olasiligi ~0.035
             "A_ekip_x2": 1.0, "A_ekip_x05": -0.5,
             "A_kurtarma_3": -0.5, "A_kurtarma_9": 0.5}
    satir = []
    for _, r in a.iterrows():
        if r["ek"] not in girdi:
            continue
        for m in ("izinli_72s", "izinli_medyan_saat", "alan_p90_ort_dk"):
            if m.startswith("alan") and not r["rota_kosuldu"]:
                continue
            dy = (r[m] - t[m]) / t[m]
            satir.append({"test": r["senaryo"], "metrik": m, "temel": t[m], "test_deger": r[m],
                          "girdi_degisim": girdi[r["ek"]], "cikti_degisim": dy,
                          "esneklik": dy / girdi[r["ek"]]})
    return pd.DataFrame(satir)


# -----------------------------------------------------------------
# C) ORUNTU KONTROLU
# -----------------------------------------------------------------
def c1_kobe(rota):
    """Modelin bir yol parcasini (100 m) tikama olasiligi: yikilma orani x yol sinifi."""
    sinif = {"residential": "Ara sokak", "tertiary": "Mahalle yolu",
             "secondary": "Ana cadde", "primary": "Ana arter"}
    satir = []
    for q in (0.01, 0.03, 0.05, 0.10, 0.20, 0.30, 0.50):
        r = {"yikilma_orani": q}
        for s, ad in sinif.items():
            k = rota.ENKAZ_KAPATMA[s]
            n = 2 * 100 / rota.BINA_CEPHE_M
            r[ad] = 1 - (1 - q * k) ** n
        satir.append(r)
    return pd.DataFrame(satir)


def c2_antakya(rota):
    """Itfaiyelerden toplanma alanlarina en hizli rotanin depremde degisme olasiligi,
    bina hasari carpanina gore (bagimsiz kapanma: 1 - carpim(1 - p))."""
    dugum, kenar0 = rota.yol_agini_hazirla()
    tesis, alan = rota.tesisleri_bagla(dugum)
    alan = alan[alan["dogrulandi"]].reset_index(drop=True)
    risk = pd.read_csv(PROJE / "data" / "processed" / "istanbul_mahalle_risk.csv",
                       encoding="utf-8-sig")
    kad = risk[risk["ilce"] == "Kadıköy"]
    temel_oran = ((kad["cok_agir_hasarli_bina_sayisi"] + kad["agir_hasarli_bina_sayisi"])
                  .sum() / kad["toplam_bina"].sum())
    yik_oran = kad["cok_agir_hasarli_bina_sayisi"].sum() / kad["toplam_bina"].sum()
    satir = []
    yollar = None
    for h in (1, 2, 3, 5, 10, 20):
        rota.HASAR_CARPANI = h
        kenar = rota.kenarlara_risk_ata(kenar0.copy())
        k, idx = rota.tekil_kenarlar(kenar, dugum)
        a, b = k["a"].to_numpy(), k["b"].to_numpy()
        p = k["p_kapanma"].to_numpy()
        if yollar is None:   # en hizli rota agaci hasardan bagimsiz (sure degismiyor)
            n = len(dugum)
            M = csr_matrix((k["sure_sn"].to_numpy() + 0.01, (a, b)), shape=(n, n))
            itf = sorted({idx[d] for d in tesis.loc[tesis["tur"] == "itfaiye", "dugum"]})
            d, onc = dijkstra(M, directed=False, indices=itf, min_only=True,
                              return_predecessors=True)[:2]
            satir_no = {(x, y): i for i, (x, y) in enumerate(zip(a, b))}
            yollar = []
            for aday in alan["erisim_dugumleri"]:
                ii = [idx[x] for x in aday]
                v = ii[int(np.argmin(d[ii]))]
                kenarlar = []
                while onc[v] >= 0:
                    kenarlar.append(satir_no[(min(v, onc[v]), max(v, onc[v]))])
                    v = onc[v]
                yollar.append(np.array(kenarlar, int))
        degisim = np.array([1 - np.prod(1 - p[e]) for e in yollar])
        satir.append({"hasar_carpani": h,
                      "agir_ve_cok_agir_oran": min(1.0, temel_oran * h),
                      "cok_agir_oran": min(1.0, yik_oran * h),
                      "rota_degisim_ort": degisim.mean(),
                      "rota_degisim_medyan": np.median(degisim),
                      "ortalama_rota_kenar": np.mean([len(e) for e in yollar])})
        log(f"   C2 hasar x{h:>2}: agir+cok agir %{100 * min(1, temel_oran * h):.1f}, "
            f"rota degisim olasiligi ort %{100 * degisim.mean():.0f}")
    rota.HASAR_CARPANI = 1.0
    return pd.DataFrame(satir)


def c3_zamanlama():
    satir = []
    for ad, ek in (("Model, nöbetçi + en ağır önce", None), ("Model, izinli + en ağır önce", None)):
        pass
    d = pd.read_csv(PROJE / "data" / "processed" / "kadikoy_dagitim_ozet.csv",
                    encoding="utf-8-sig").set_index(["kapasite", "politika"])
    for kap, ad in (("nobetci", "Model: yalnızca nöbetçi vardiya"),
                    ("izinli_cagrisi", "Model: + izinli personel"),
                    ("dis_takviye", "Model: + 10 dış ekip")):
        r = d.loc[(kap, "en_agir_once")]
        satir.append({"kaynak": ad, "medyan_saat": r["kadikoy_cok_agir_medyan_saat_ort"],
                      "ilk_24s_pay": r["kadikoy_cok_agir_24s_oran_ort"],
                      "olcu": "çok ağır hasarlı binaya ilk ekibin varışı"})
    satir += [
        {"kaynak": "Haiti 2010 (Macintyre vd. 2011)", "medyan_saat": HAITI_MEDYAN_CIKARMA_SAAT,
         "ilk_24s_pay": np.nan, "olcu": "kurtarılanların medyan çıkarılma süresi (102 kişi)"},
        {"kaynak": "Ermenistan 1988 (Macintyre vd. 2006)", "medyan_saat": np.nan,
         "ilk_24s_pay": ERMENISTAN_ILK24,
         "olcu": "canlı kurtarılanların ilk 24 saatteki payı (çoğu yakın / komşu)"},
        {"kaynak": "Marmara 1999", "medyan_saat": 6.7, "ilk_24s_pay": np.nan,
         "olcu": "hastaneye ulaşan yaralıların ortalama mahsur kalma süresi"},
    ]
    return pd.DataFrame(satir)


# -----------------------------------------------------------------
# GRAFIK
# -----------------------------------------------------------------
def ciz(a, b, c1, c2, c3):
    fig, ax = plt.subplots(2, 3, figsize=(17, 10))
    # A
    x = a[a["ek"] != "temel"]
    t = a[a["ek"] == "temel"].iloc[0]
    y = np.arange(len(x))
    ax[0, 0].barh(y, 100 * x["izinli_72s"], xerr=100 * x["izinli_72s_ga"], color="#4575b4",
                  capsize=3)
    ax[0, 0].axvline(100 * t["izinli_72s"], color="k", lw=1)
    ax[0, 0].set_yticks(y)
    ax[0, 0].set_yticklabels(x["senaryo"], fontsize=8)
    ax[0, 0].set_xlabel("%")
    ax[0, 0].set_title("A) Stres testleri: çok ağır hasarlılara 72 saatte ulaşma\n"
                       "(izinli + en ağır önce; çizgi = temel; hata çubuğu %95 GA)", fontsize=9)
    for i, v in enumerate(x["izinli_72s"]):
        ax[0, 0].text(100 * v + 1, i, f"%{100 * v:.0f}", va="center", fontsize=8)
    ax[0, 0].set_xlim(0, 110)
    # B - rota
    yb = np.arange(len(b))
    ax[0, 1].barh(yb - 0.2, b["alan_p90_ort_dk"], 0.4, color="#fdae61",
                  label="toplanma alanı p90 ortalaması (dk)")
    ax[0, 1].barh(yb + 0.2, 10 * b["alan_p90_7dk_ustu"], 0.4, color="#d73027",
                  label="p90 > 7 dk olan alan oranı (×10 = %)")
    ax[0, 1].set_yticks(yb)
    ax[0, 1].set_yticklabels(b["senaryo"], fontsize=8)
    ax[0, 1].legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.06), ncol=2)
    ax[0, 1].set_title("B) Senaryolar: dakika ölçeğinde erişim (itfaiye → toplanma alanı)",
                       fontsize=9)
    # B - dagitim
    ax[0, 2].barh(yb - 0.2, 100 * b["izinli_72s"], 0.4, xerr=100 * b["izinli_72s_ga"],
                  color="#4575b4", capsize=2, label="ortalama (±%95 GA)")
    ax[0, 2].barh(yb + 0.2, 100 * b["izinli_72s_kotu5"], 0.4, color="#91bfdb",
                  label="en kötü %5 tekrar")
    ax[0, 2].set_yticks(yb)
    ax[0, 2].set_yticklabels(b["senaryo"], fontsize=8)
    ax[0, 2].set_xlim(0, 105)
    ax[0, 2].set_xlabel("%")
    ax[0, 2].legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2)
    ax[0, 2].set_title("B) Senaryolar: çok ağır hasarlılara 72 saatte ulaşma\n"
                       "(izinli + en ağır önce)", fontsize=9)
    # C1
    for col, renk in zip(c1.columns[1:], ["#d73027", "#fc8d59", "#91bfdb", "#4575b4"]):
        ax[1, 0].plot(100 * c1["yikilma_orani"], 100 * c1[col], "o-", color=renk, label=col)
    ax[1, 0].axhspan(40, 60, color="#ccc", alpha=0.5)
    ax[1, 0].text(31, 52, "Kobe 1995 en ağır bölgeler:\nbağlantıların ~yarısı tıkalı",
                  fontsize=7)
    ax[1, 0].axvspan(0.5, 3, color="#ffffbf", alpha=0.8)
    ax[1, 0].text(3.5, 75, "← Kadıköy (İBB senaryosu)", fontsize=7)
    ax[1, 0].set_xlabel("Bina yıkılma oranı (%)")
    ax[1, 0].set_ylabel("100 m'lik yol parçasının tıkanma olasılığı (%)")
    ax[1, 0].legend(fontsize=7)
    ax[1, 0].set_title("C1) Model: tıkanma ↑ yıkılma oranı, ↓ yol genişliği\n"
                       "(Kobe 1995'te gözlenen örüntü, Ieda vd.)", fontsize=9)
    ax[1, 0].grid(alpha=0.3)
    # C2
    # x ekseni YIKILMA (cok agir hasar) orani: Antakya referanslari da yikilma orani
    ax[1, 1].plot(100 * c2["cok_agir_oran"], 100 * c2["rota_degisim_ort"], "o-",
                  color="#4575b4", label="Model (Kadıköy ağı, hasar ×1…×20)")
    ax[1, 1].axhline(100 * ANTAKYA_ROTA_DEGISIM, color="#d73027", ls="--",
                     label="Antakya 2023: rotaların %80'i değişti (Awan vd. 2024)")
    ax[1, 1].axvspan(100 * HATAY_IL_YIKILAN_ORAN, 100 * ANTAKYA_TESCILLI_YIKILAN,
                     color="#fee090", alpha=0.6,
                     label="Hatay/Antakya yıkılma oranı aralığı\n"
                           "(il geneli %6.7 – Antakya tescilli yapılar %52)")
    for _, r in c2.iterrows():
        ax[1, 1].annotate(f"×{r['hasar_carpani']:.0f}", (100 * r["cok_agir_oran"],
                                                         100 * r["rota_degisim_ort"]),
                          fontsize=7, xytext=(3, -10), textcoords="offset points")
    ax[1, 1].set_xscale("log")
    ax[1, 1].set_xticks([0.5, 1, 2, 5, 10, 20, 50])
    ax[1, 1].get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax[1, 1].xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax[1, 1].set_xlabel("Bina yıkılma (çok ağır hasar) oranı (%, log)")
    ax[1, 1].set_ylabel("Rotanın değişmesi gereken pay (%)")
    ax[1, 1].set_ylim(0, 105)
    ax[1, 1].legend(fontsize=7, loc="lower right", framealpha=0.95)
    ax[1, 1].set_title("C2) Antakya karşılaştırması: en hızlı rotanın\n"
                       "depremde bozulma olasılığı", fontsize=9)
    ax[1, 1].grid(alpha=0.3)
    # C3
    c3p = c3.dropna(subset=["medyan_saat"])
    ax[1, 2].barh(range(len(c3p)), c3p["medyan_saat"],
                  color=["#4575b4" if s.startswith("Model") else "#999" for s in c3p["kaynak"]])
    ax[1, 2].set_yticks(range(len(c3p)))
    ax[1, 2].set_yticklabels(c3p["kaynak"], fontsize=8)
    for i, v in enumerate(c3p["medyan_saat"]):
        ax[1, 2].text(v + 1, i, f"{v:.0f} sa", va="center", fontsize=8)
    ax[1, 2].set_xlabel("saat")
    ax[1, 2].set_title("C3) Zamanlama: model (ilk ekibin varışı, medyan)\n"
                       "vs literatür (gri; ölçüler farklı, yalnızca büyüklük sırası)", fontsize=9)
    fig.suptitle("Model doğrulaması – A) stres testleri  B) senaryo karşılaştırması  "
                 "C) gerçek olaylarla örüntü kontrolü", fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.subplots_adjust(hspace=0.45)
    yol = ORNEK / "model_dogrulama.png"
    fig.savefig(yol, dpi=125)
    plt.close(fig)
    log(f"   Grafik: {yol.relative_to(PROJE)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--senaryo", type=int, default=1000, help="03 Monte Carlo senaryo sayisi")
    ap.add_argument("--tekrar", type=int, default=300, help="05 tekrar sayisi")
    ap.add_argument("--is", dest="is_sayisi", type=int, default=6, help="paralel kosu")
    ap.add_argument("--yeniden", action="store_true")
    ap.add_argument("--yalniz", choices=["AB", "C"], default=None)
    args = ap.parse_args()
    DIZIN.mkdir(parents=True, exist_ok=True)

    a = b = c1 = c2 = c3 = None
    if args.yalniz in (None, "AB"):
        log("A + B) Kosular")
        sonuc = tum_kosular(args.senaryo, args.tekrar, args.is_sayisi, args.yeniden)
        a = tablo(A_TESTLER, sonuc)
        b = tablo(B_SENARYOLAR, sonuc)
        a.to_csv(DIZIN / "A_stres_testleri.csv", index=False, encoding="utf-8-sig")
        b.to_csv(DIZIN / "B_senaryolar.csv", index=False, encoding="utf-8-sig")
        e = esneklik(a)
        e.to_csv(DIZIN / "A_esneklik.csv", index=False, encoding="utf-8-sig")
    else:
        a = pd.read_csv(DIZIN / "A_stres_testleri.csv", encoding="utf-8-sig")
        b = pd.read_csv(DIZIN / "B_senaryolar.csv", encoding="utf-8-sig")
        e = pd.read_csv(DIZIN / "A_esneklik.csv", encoding="utf-8-sig")
    if args.yalniz in (None, "C"):
        log("C) Oruntu kontrolu")
        rota = modul("03_kadikoy_rota_analizi.py", "rota")
        c1 = c1_kobe(rota)
        c2 = c2_antakya(rota)
        c3 = c3_zamanlama()
        c1.to_csv(DIZIN / "C1_kobe_tikanma.csv", index=False, encoding="utf-8-sig")
        c2.to_csv(DIZIN / "C2_antakya_rota.csv", index=False, encoding="utf-8-sig")
        c3.to_csv(DIZIN / "C3_zamanlama.csv", index=False, encoding="utf-8-sig")
    else:
        c1 = pd.read_csv(DIZIN / "C1_kobe_tikanma.csv", encoding="utf-8-sig")
        c2 = pd.read_csv(DIZIN / "C2_antakya_rota.csv", encoding="utf-8-sig")
        c3 = pd.read_csv(DIZIN / "C3_zamanlama.csv", encoding="utf-8-sig")
    ciz(a, b, c1, c2, c3)

    pd.set_option("display.width", 250)
    log("\n=== A) STRES TESTLERI ===")
    log(a[["senaryo", "izinli_72s", "izinli_72s_ga", "izinli_72s_kotu5", "izinli_medyan_saat",
           "dis_72s", "alan_p90_ort_dk", "alan_p90_7dk_ustu", "ulasilamaz_ort"]]
        .round(4).to_string(index=False))
    log("\n  Esneklik (cikti % degisimi / girdi % degisimi):")
    log(e.round(3).to_string(index=False))
    log("\n=== B) SENARYO KARSILASTIRMASI ===")
    log(b[["senaryo", "alan_medyan_ort_dk", "alan_p90_ort_dk", "alan_p90_7dk_ustu",
           "alan_p90_en_kotu_dk", "ulasilamaz_ort", "izinli_72s", "izinli_72s_ga",
           "izinli_72s_kotu5", "izinli_medyan_saat", "dis_72s"]].round(4).to_string(index=False))
    log("\n=== C1) Yol parcasi (100 m) tikanma olasiligi ===")
    log(c1.round(3).to_string(index=False))
    log("\n=== C2) Antakya karsilastirmasi ===")
    log(c2.round(4).to_string(index=False))
    log(f"  Referans: Antakya %{100 * ANTAKYA_ROTA_DEGISIM:.0f}, Kahramanmaras "
        f"%{100 * KAHRAMANMARAS_ROTA_DEGISIM:.0f} (Awan vd. 2024); Hatay il geneli yikilan "
        f"~%{100 * HATAY_IL_YIKILAN_ORAN:.1f}, Antakya tescilli yapilarda yikilan "
        f"%{100 * ANTAKYA_TESCILLI_YIKILAN:.0f}")
    log("\n=== C3) Zamanlama ===")
    log(c3.round(3).to_string(index=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
