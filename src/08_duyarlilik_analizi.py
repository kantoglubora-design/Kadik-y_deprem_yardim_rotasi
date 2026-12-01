# -*- coding: utf-8 -*-
"""
08 - DUYARLILIK ANALIZI (tek seferde bir parametre + kotumser/iyimser uclar)

data/parametreler.csv'deki her parametre sirayla DUSUK ve YUKSEK degerine
cekilir (digerleri ORTA), model yeniden kosulur ve temel ciktilarin ne kadar
degistigi olculur. Ayrica tum parametrelerin birlikte kotumser / iyimser
uca cekildigi iki senaryo kosulur. Tum kosular ayni rastgele tohumla yapilir
(ortak rastgele sayilar), boylece farklar parametreden kaynaklanir.

Iki model:
  A) 03 rota analizi (dakika olcegi): yol parametreleri
     metrikler: toplanma alanlarina itfaiyenin kotu durum (p90) suresi,
                p90 > 7 dk olan alan orani
  B) 05 dagitim simulasyonu (saat olcegi): yol + kapasite + kurtarma parametreleri
     metrikler (Kadikoy, en agir hasarli once):
       - izinli personel senaryosu: cok agir hasarlilarin 72 saatte ulasilan payi
       - izinli personel senaryosu: cok agir hasarlilara medyan ilk ulasma (saat)
       - dis takviye senaryosu    : cok agir hasarlilarin 72 saatte ulasilan payi
  C) 01 risk skoru agirliklari: alternatif agirliklarla Kadikoy mahalle
     siralamasinin ne kadar degistigi (Spearman, ilk 5 ortusmesi)

Kosu sonuclari data/processed/duyarlilik/ altina yazilir; yarida kalirsa
yeniden calistirmak mevcut kosulari atlar (--yeniden ile hepsini tekrarlar).

Ciktilar:
  data/processed/duyarlilik/duyarlilik_ozet.csv
  data/processed/duyarlilik/risk_agirlik_duyarliligi.csv
  examples/duyarlilik_tornado.png

Kullanim:
    python src/08_duyarlilik_analizi.py                # 30 tekrar (05), 100 senaryo (03)
    python src/08_duyarlilik_analizi.py --tekrar 50 --yeniden
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
SRC = PROJE / "src"
DIZIN_REL = "data/processed/duyarlilik"
DIZIN = PROJE / DIZIN_REL
ORNEK = PROJE / "examples"
sys.path.insert(0, str(SRC))
from parametreler import tablo  # noqa: E402

ROTA_PARAMETRELERI = ["HIZ_CARPANI", "ENKAZ_CARPANI", "BINA_CEPHE_M", "KOPRU_HASAR_P",
                      "TUNEL_HASAR_P", "ZEMIN_KATSAYI", "ACIL_YOL_CARPAN",
                      "ERISIM_YARICAP_M"]
# Dagitim simulasyonunu etkileyen parametreler (03'un yol parametreleri de dahil;
# ERISIM yalnizca 03'te, VARDIYA sabit (veri), iskele / tsunami ayri incelendi)
DAGITIM_PARAMETRELERI = [
    "KURTARMA_SAAT", "CALISMA_SAAT_GUN", "COK_AGIR_KURTARMA_PAYI", "AGIR_PAYI",
    "KURTARMA_CV", "IZINLI_SAAT", "IZINLI_CARPAN", "DIS_TAKVIYE_SAAT",
    "DIS_TAKVIYE_EKIP", "GRUP_CARPANI", "YANGIN_ARACI_KURTARMA_PAYI", "EKIP_KISI",
    "ENKAZ_YURUME_HIZI_MS", "HIZ_CARPANI", "ENKAZ_CARPANI", "BINA_CEPHE_M",
    "KOPRU_HASAR_P", "ACIL_YOL_CARPAN"]
KOMBINASYONLAR = "izinli_cagrisi:en_agir_once,dis_takviye:en_agir_once"


def log(msg):
    print(msg, flush=True)


def kos(betik, ek, ortam, argumanlar, yeniden):
    """Bir kosu; cikti zaten varsa atla."""
    hedef = DIZIN / (("kadikoy_dagitim_ozet" if betik.startswith("05") else
                      "kadikoy_toplanma_erisim") + f"{ek}.csv")
    if hedef.exists() and not yeniden:
        return hedef
    env = {k: v for k, v in os.environ.items()
           if k not in ("DEPREM_PARAMETRE", "DEPREM_DUZEY", "DEPREM_SENARYO")}
    env.update(ortam)
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-X", "utf8", str(SRC / betik), *argumanlar,
                        "--hafif", "--cikti-dizini", DIZIN_REL, "--cikti-eki", ek],
                       cwd=PROJE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0 or not hedef.exists():
        log(r.stdout[-2000:] + r.stderr[-3000:])
        raise SystemExit(f"Kosu basarisiz: {betik} {ek}")
    return hedef


def kosular(parametreler):
    """(etiket, ek, ortam) listesi: orta + her parametre dusuk/yuksek + iki uc."""
    liste = [("orta", "_orta", {})]
    for ad in parametreler:
        for d in ("dusuk", "yuksek"):
            liste.append((f"{ad}:{d}", f"_{ad}_{d}", {"DEPREM_DUZEY": f"{ad}={d}"}))
    liste += [("kotumser", "_kotumser", {"DEPREM_SENARYO": "kotumser"}),
              ("iyimser", "_iyimser", {"DEPREM_SENARYO": "iyimser"})]
    return liste


# -----------------------------------------------------------------
# A) ROTA ANALIZI
# -----------------------------------------------------------------
def rota_metrikleri(yol):
    d = pd.read_csv(yol, encoding="utf-8-sig")
    d = d[d["dogrulandi"]]
    p90 = d["itf_p90_dk"].replace(np.inf, np.nan)
    return {"alan_p90_ort_dk": p90.mean(),
            "alan_p90_7dk_ustu_oran": (d["itf_p90_dk"] > 7).mean()}


def rota_duyarliligi(senaryo, yeniden):
    satir = []
    liste = kosular(ROTA_PARAMETRELERI)
    for i, (etiket, ek, ortam) in enumerate(liste, 1):
        log(f"   [03 {i}/{len(liste)}] {etiket}")
        yol = kos("03_kadikoy_rota_analizi.py", ek, ortam,
                  ["--senaryo", str(senaryo)], yeniden)
        satir.append({"model": "03_rota", "kosu": etiket, **rota_metrikleri(yol)})
    return pd.DataFrame(satir)


# -----------------------------------------------------------------
# B) DAGITIM SIMULASYONU
# -----------------------------------------------------------------
def dagitim_metrikleri(yol):
    d = pd.read_csv(yol, encoding="utf-8-sig").set_index(["kapasite", "politika"])
    iz = d.loc[("izinli_cagrisi", "en_agir_once")]
    dt = d.loc[("dis_takviye", "en_agir_once")]
    return {"izinli_cok_agir_72s": iz["kadikoy_cok_agir_72s_oran_ort"],
            "izinli_cok_agir_medyan_saat": iz["kadikoy_cok_agir_medyan_saat_ort"],
            "izinli_tum_72s": iz["kadikoy_72s_oran_ort"],
            "dis_takviye_cok_agir_72s": dt["kadikoy_cok_agir_72s_oran_ort"]}


def dagitim_duyarliligi(tekrar, yeniden):
    satir = []
    liste = kosular(DAGITIM_PARAMETRELERI)
    for i, (etiket, ek, ortam) in enumerate(liste, 1):
        log(f"   [05 {i}/{len(liste)}] {etiket}")
        yol = kos("05_kadikoy_dagitim_simulasyonu.py", ek, ortam,
                  ["--tekrar", str(tekrar), "--sadece", KOMBINASYONLAR], yeniden)
        satir.append({"model": "05_dagitim", "kosu": etiket, **dagitim_metrikleri(yol)})
    return pd.DataFrame(satir)


# -----------------------------------------------------------------
# C) RISK AGIRLIKLARI
# -----------------------------------------------------------------
AGIRLIK_SETLERI = {"mevcut (0.45/0.35/0.20)": (0.45, 0.35, 0.20),
                   "esit (1/3)": (1 / 3, 1 / 3, 1 / 3),
                   "bina agirlikli (0.6/0.25/0.15)": (0.60, 0.25, 0.15),
                   "insan agirlikli (0.3/0.5/0.2)": (0.30, 0.50, 0.20),
                   "altyapi agirlikli (0.3/0.3/0.4)": (0.30, 0.30, 0.40)}


def risk_agirlik_duyarliligi():
    d = pd.read_csv(PROJE / "data" / "processed" / "istanbul_mahalle_risk.csv",
                    encoding="utf-8-sig")
    k = d[d["ilce"] == "Kadıköy"].set_index("mahalle")
    temel = None
    satir = []
    for ad, (wb, wi, wa) in AGIRLIK_SETLERI.items():
        skor = wb * k["bilesen_bina"] + wi * k["bilesen_insan"] + wa * k["bilesen_altyapi"]
        sira = skor.rank(ascending=False)
        ilk5 = list(sira.sort_values().index[:5])
        if temel is None:
            temel = (sira, set(ilk5))
        satir.append({"agirlik_seti": ad,
                      "spearman_mevcut_ile": round(sira.corr(temel[0], method="spearman"), 3),
                      "ilk5_ortusme": len(set(ilk5) & temel[1]),
                      "ilk5": ", ".join(ilk5)})
    t = pd.DataFrame(satir)
    t.to_csv(DIZIN / "risk_agirlik_duyarliligi.csv", index=False, encoding="utf-8-sig")
    return t


# -----------------------------------------------------------------
# OZET VE TORNADO
# -----------------------------------------------------------------
METRIK_ETIKET = {
    "izinli_cok_agir_72s": ("Çok ağır hasarlılara 72 saatte ulaşma\n(izinli personel, en ağır önce)", True),
    "izinli_cok_agir_medyan_saat": ("Çok ağır hasarlılara medyan ilk ulaşma (saat)\n(izinli personel, en ağır önce)", False),
    "dis_takviye_cok_agir_72s": ("Çok ağır hasarlılara 72 saatte ulaşma\n(+ dış takviye)", True),
    "alan_p90_ort_dk": ("Toplanma alanlarına itfaiye kötü durum (p90)\nortalama süre (dk)", False),
}


def ozetle(df):
    t = tablo()
    satir = []
    for model, g in df.groupby("model"):
        g = g.set_index("kosu")
        metrikler = [c for c in g.columns if c != "model"]
        params = sorted({k.split(":")[0] for k in g.index if ":" in k})
        for ad in params:
            for m in metrikler:
                satir.append({
                    "model": model, "parametre": ad, "metrik": m,
                    "kaynak_turu": t[ad]["kaynak_turu"],
                    "deger_dusuk": float(t[ad]["dusuk"]), "deger_orta": float(t[ad]["orta"]),
                    "deger_yuksek": float(t[ad]["yuksek"]),
                    "sonuc_orta": g.at["orta", m],
                    "sonuc_dusuk": g.at[f"{ad}:dusuk", m],
                    "sonuc_yuksek": g.at[f"{ad}:yuksek", m],
                    "sonuc_kotumser": g.at["kotumser", m],
                    "sonuc_iyimser": g.at["iyimser", m]})
    o = pd.DataFrame(satir)
    # Her model yalnizca kendi metriklerini uretir (03 kosularinda 05 metrigi yok)
    o = o.dropna(subset=["sonuc_orta", "sonuc_dusuk", "sonuc_yuksek"])
    o["etki_araligi"] = (o["sonuc_yuksek"] - o["sonuc_dusuk"]).abs()
    o.to_csv(DIZIN / "duyarlilik_ozet.csv", index=False, encoding="utf-8-sig")
    return o


def tornado(o):
    metrikler = [m for m in METRIK_ETIKET if m in set(o["metrik"])]
    fig, eksen = plt.subplots(1, len(metrikler), figsize=(5.2 * len(metrikler), 7.5))
    eksen = np.atleast_1d(eksen)
    renk_tur = {"veri": "#1a9850", "literatur": "#4575b4", "literatur_yontem": "#91bfdb",
                "varsayim": "#fc8d59"}
    for ax, m in zip(eksen, metrikler):
        g = o[o["metrik"] == m].sort_values("etki_araligi").tail(10)
        yuzde, ad = METRIK_ETIKET[m][1], METRIK_ETIKET[m][0]
        k = 100 if yuzde else 1
        orta = g["sonuc_orta"].iloc[0] * k
        for i, (_, r) in enumerate(g.iterrows()):
            lo, hi = r["sonuc_dusuk"] * k, r["sonuc_yuksek"] * k
            ax.barh(i, lo - orta, left=orta, color="#b2abd2", edgecolor="#555", lw=0.5)
            ax.barh(i, hi - orta, left=orta, color="#e66101", edgecolor="#555", lw=0.5,
                    alpha=0.85)
            ax.text(min(lo, hi), i, f"{min(lo, hi):.0f} ", va="center", ha="right",
                    fontsize=7)
            ax.text(max(lo, hi), i, f" {max(lo, hi):.0f}", va="center", ha="left",
                    fontsize=7)
        ax.set_yticks(range(len(g)))
        ax.set_yticklabels(g["parametre"], fontsize=8)
        for tick, tur in zip(ax.get_yticklabels(), g["kaynak_turu"]):
            tick.set_color(renk_tur.get(tur, "#333"))
        ax.axvline(orta, color="#000", lw=1)
        ks = o[o["metrik"] == m].iloc[0]
        ax.axvspan(min(ks["sonuc_kotumser"], ks["sonuc_iyimser"]) * k,
                   max(ks["sonuc_kotumser"], ks["sonuc_iyimser"]) * k, color="#ddd",
                   alpha=0.5, zorder=-1)
        ax.set_title(ad, fontsize=9)
        ax.set_xlabel("%" if yuzde else "")
        ax.grid(axis="x", alpha=0.3)
    from matplotlib.patches import Patch
    el = [Patch(color="#b2abd2", label="parametre DÜŞÜK değerde"),
          Patch(color="#e66101", label="parametre YÜKSEK değerde"),
          Patch(color="#ddd", label="tüm parametreler kötümser ↔ iyimser")] + \
         [Patch(color=c, label=f"ad rengi: {t}") for t, c in renk_tur.items()]
    fig.legend(handles=el, loc="lower center", ncol=4, fontsize=8, frameon=False)
    fig.suptitle("Duyarlılık analizi – her parametre tek tek düşük/yüksek değere çekildiğinde "
                 "sonuçlar (siyah çizgi: tüm parametreler orta)", fontsize=11)
    fig.tight_layout(rect=(0, 0.06, 1, 0.96))
    yol = ORNEK / "duyarlilik_tornado.png"
    fig.savefig(yol, dpi=130)
    plt.close(fig)
    log(f"   Grafik: {yol.relative_to(PROJE)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tekrar", type=int, default=30, help="05 icin tekrar sayisi")
    ap.add_argument("--senaryo", type=int, default=100, help="03 icin Monte Carlo sayisi")
    ap.add_argument("--yeniden", action="store_true", help="mevcut kosulari da tekrarla")
    ap.add_argument("--yalniz", choices=["03", "05"], default=None)
    args = ap.parse_args()
    DIZIN.mkdir(parents=True, exist_ok=True)

    parcalar = []
    if args.yalniz in (None, "03"):
        log("A) 03 rota analizi duyarliligi")
        parcalar.append(rota_duyarliligi(args.senaryo, args.yeniden))
    if args.yalniz in (None, "05"):
        log("B) 05 dagitim simulasyonu duyarliligi")
        parcalar.append(dagitim_duyarliligi(args.tekrar, args.yeniden))
    df = pd.concat(parcalar, ignore_index=True)
    df.to_csv(DIZIN / "duyarlilik_kosular.csv", index=False, encoding="utf-8-sig")
    o = ozetle(df)
    tornado(o)
    log("C) Risk skoru agirliklari")
    r = risk_agirlik_duyarliligi()

    log("\n=== EN ETKILI PARAMETRELER ===")
    for m, (ad, yuzde) in METRIK_ETIKET.items():
        g = o[o["metrik"] == m].sort_values("etki_araligi", ascending=False).head(6)
        if g.empty:
            continue
        k = 100 if yuzde else 1
        b = "%" if yuzde else ""
        log(f"  {ad.splitlines()[0]} (orta {g['sonuc_orta'].iloc[0] * k:.1f}{b}; "
            f"kotumser {g['sonuc_kotumser'].iloc[0] * k:.1f}{b}, "
            f"iyimser {g['sonuc_iyimser'].iloc[0] * k:.1f}{b}):")
        for _, x in g.iterrows():
            log(f"    {x['parametre']:27s} [{x['kaynak_turu']:16s}] dusuk "
                f"{x['sonuc_dusuk'] * k:6.1f}{b} | yuksek {x['sonuc_yuksek'] * k:6.1f}{b}")
    log("\n=== RISK AGIRLIKLARI (Kadikoy mahalle siralamasi) ===")
    log(r.to_string(index=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
