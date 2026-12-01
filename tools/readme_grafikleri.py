# -*- coding: utf-8 -*-
"""
README icin ozet sonuc grafikleri -> docs/img/sonuc_*.png

    python tools/readme_grafikleri.py

Girdi: data/processed/ altindaki 03 / 05 / 07 ciktilari.
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import PercentFormatter  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
PROC = PROJE / "data" / "processed"
CIKTI = PROJE / "docs" / "img"
CIKTI.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                     "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.25, "axes.axisbelow": True})
MAVI, KIRMIZI, GRI, TURUNCU = "#2b6cb0", "#c53030", "#a0aec0", "#dd6b20"


def kaydet(fig, ad):
    yol = CIKTI / ad
    fig.savefig(yol, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("kaydedildi:", yol)


# ---------------------------------------------------------------- 1) Mahalle ozeti
e = pd.read_csv(PROC / "kadikoy_mahalle_erisim.csv")
d = pd.read_csv(PROC / "kadikoy_dagitim_mahalle.csv")
m = e.merge(d[["mahalle", "cok_agir_72s", "cok_agir_medyan"]], on="mahalle")
m = m.sort_values("risk_skoru")
y = np.arange(len(m))

fig, ax = plt.subplots(1, 3, figsize=(13, 6.5), sharey=True)
ax[0].barh(y, m["risk_skoru"], color=MAVI)
ax[0].set_title("Risk skoru (0–1)")
ax[0].set_yticks(y, m["mahalle"])

ax[1].barh(y, m["itf_p90_dk"], color=TURUNCU, label="p90 (kötü durum)")
ax[1].scatter(m["itf_medyan_dk"], y, color="black", s=14, zorder=3, label="medyan")
ax[1].axvline(10, color=KIRMIZI, ls="--", lw=1)
ax[1].text(10, len(m) - 0.3, " 10 dk eşiği", color=KIRMIZI, fontsize=8, va="top")
ax[1].set_title("İtfaiye ulaşım süresi (dk)")
ax[1].legend(loc="center right", fontsize=8, frameon=False)

renk = [KIRMIZI if v < 0.5 else TURUNCU if v < 0.8 else "#2f855a" for v in m["cok_agir_72s"]]
ax[2].barh(y, m["cok_agir_72s"], color=renk)
for yi, (o, s) in enumerate(zip(m["cok_agir_72s"], m["cok_agir_medyan"])):
    ax[2].text(o + 0.01, yi, f"medyan {s:.0f} sa", va="center", fontsize=7.5, color="#4a5568")
ax[2].set_xlim(0, 1.35)
ax[2].set_xticks([0, 0.25, 0.5, 0.75, 1.0])
ax[2].xaxis.set_major_formatter(PercentFormatter(1.0))
ax[2].set_title("72 saatte ulaşılan çok ağır hasarlı bina")
fig.suptitle("Kadıköy mahalleleri: risk, itfaiye erişimi ve kurtarma "
             "(İBB Mw 7.5, izinli personel + en ağır bina önce)", fontsize=12, x=0.02, ha="left")
fig.text(0.02, -0.01, "Kaynak: src/03 (1.000 senaryo) ve src/05 (100 tekrar) çıktıları. "
         "Yollar dakikalar düzeyinde gecikme yaratır; asıl darboğaz ekip sayısıdır.",
         fontsize=8, color="#4a5568")
fig.tight_layout()
kaydet(fig, "sonuc_mahalle_ozeti.png")

# ---------------------------------------------------------------- 2) Toplanma alanlari
fig, ax = plt.subplots(figsize=(10, 4.2))
kutular = np.arange(0, 10.5, 0.5)
for ek, ad, renk in [("", "Deprem (tsunami yok)", MAVI), ("_tsunami_LSY", "Deprem + tsunami LSY", KIRMIZI)]:
    t = pd.read_csv(PROC / f"kadikoy_toplanma_erisim{ek}.csv")
    t = t[t["dogrulandi"] == True]  # noqa: E712
    s90 = t["itf_p90_dk"].replace([np.inf, -np.inf], np.nan)
    sonlu = s90.dropna()
    ek_not = f", {s90.isna().sum()} alan p90'da ulaşılamaz" if s90.isna().any() else ""
    ax.hist(s90.fillna(10).clip(upper=10), bins=kutular, alpha=0.6, color=renk,
            label=f"{ad} — ort. {sonlu.mean():.1f} dk, en kötü {sonlu.max():.1f} dk{ek_not}")
ax.axvline(7, color=GRI, ls="--", lw=1)
ax.set_xlabel("İtfaiyenin toplanma alanına ulaşma süresi, p90 (dk)  —  son sütun: 10 dk üstü / ulaşılamaz")
ax.set_ylabel("Toplanma alanı sayısı")
ax.set_title("138 doğrulanmış toplanma alanının itfaiye erişim süresi (senaryoların %90'ında bu süre veya daha kısa)",
             fontsize=10.5, loc="left")
ax.legend(frameon=False, fontsize=9, loc="upper right")
fig.tight_layout()
kaydet(fig, "sonuc_toplanma_erisim.png")

# ---------------------------------------------------------------- 3) Tsunami karsilastirmasi
k = pd.read_csv(PROC / "tsunami" / "karsilastirma_dagitim.csv")
k = k[k["politika"] == "en_agir_once"]
sira = ["tsunami yok", "PIN yol", "PIN yol+bina", "LSBC yol", "LSBC yol+bina", "LSY yol",
        "LSY yol+bina (düşük kırılg.)", "LSY yol+bina", "LSY yol+bina (yüksek kırılg.)"]
kap = [("nobetci", "Yalnız nöbetçi", GRI), ("izinli_cagrisi", "İzinli personel çağrılır", MAVI),
       ("dis_takviye", "Dış takviye (karayolu)", "#2f855a"), ("deniz_takviye", "Dış takviye (deniz)", TURUNCU)]
p = k.pivot(index="varyant", columns="kapasite", values="cok_agir_72s").reindex(sira)
fig, ax = plt.subplots(figsize=(11, 5.5))
y = np.arange(len(sira))
h = 0.2
for i, (kod, ad, renk) in enumerate(kap):
    ax.barh(y + (i - 1.5) * h, p[kod], height=h, color=renk, label=ad)
ax.set_yticks(y, [s.replace("kırılg.", "kırılganlık") for s in sira])
ax.invert_yaxis()
ax.xaxis.set_major_formatter(PercentFormatter(1.0))
ax.set_xlim(0, 1.05)
ax.set_xlabel("72 saatte ulaşılan çok ağır hasarlı bina oranı")
ax.set_title("Tsunami senaryoları: yol + iskele kaybı tek başına küçük, bina hasarı eklenince büyük etki",
             fontsize=11, loc="left")
ax.legend(frameon=False, fontsize=8.5, loc="lower right")
fig.text(0.01, -0.02, "Politika: en ağır hasarlı bina önce. 'yol' = taşkın yolları ve iskeleleri kapatır; "
         "'yol+bina' = su basan binalarda ek kurtarma talebi. Kaynak: src/07_tsunami_karsilastirma.py",
         fontsize=8, color="#4a5568")
fig.tight_layout()
kaydet(fig, "sonuc_tsunami_karsilastirma.png")
