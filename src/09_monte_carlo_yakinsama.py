# -*- coding: utf-8 -*-
"""
09 - MONTE CARLO YAKINSAMA ANALIZI

Soru: Senaryo / tekrar sayisi arttikca sonuclar kararli hale geliyor mu?
300 yeterli mi, yoksa 1.000+ mi gerekiyor?

Yontem
------
Tek bir uzun zincir kosulur (varsayilan 5.000) ve N = 300, 500, 1.000, 2.000,
5.000 icin ILK N senaryo / tekrar uzerinden olcumler hesaplanir (ic ice
ornekler: yakinsama egrisi). Ayrica 5.000 senaryo N buyuklugunde AYRIK
gruplara bolunur (ornegin 16 x 300); gruplar arasi fark, o N'de tahminin
gercekte ne kadar oynadigini gosterir (ampirik hata; GA ile karsilastirilir).

Bolum A - 03 rota erisilebilirligi (138 dogrulanmis toplanma alani; itfaiye
          ve en yakin hastane). Senaryo = yol kapanmalarinin bir cekilisi.
Bolum B - 05 dagitim simulasyonu (Kadikoy; izinli personel + en agir
          hasarli once). Tekrar = kapanmalar + coken binalar + ekipler.

Raporlanan olcumler (her N icin)
--------------------------------
Bolum A (sure: dakika, araclarin ulasabildigi alan-senaryo ciftleri uzerinden):
  ortalama ulasim suresi + %95 GA     (senaryo ortalamalari uzerinden, MLT)
  medyan ulasim suresi + %95 GA       (senaryo bazinda yeniden ornekleme)
  ulasilamama olasiligi + %95 GA      (Wilson araligi)
  en kotu %5 senaryo: VaR95 (senaryo ortalamasinin 95. yuzdeligi) ve
                      CVaR95 (en kotu %5 senaryonun ortalamasi) + %95 GA
  alan bazinda p90 kararliligi        (N'deki p90 ile 5.000'deki p90 farki)
Bolum B (Kadikoy, cok agir hasarli binalar):
  72 saatte ilk ekibin ulastigi pay: ortalama + %95 GA, medyan + %95 GA,
  en kotu %5 tekrar (5. yuzdelik ve en kotu %5'in ortalamasi) + %95 GA
  ilk ulasma suresi: ortalama ve medyan (saat) + %95 GA
  ulasilamama olasiligi

Ciktilar (data/processed/monte_carlo/):
  03_senaryo_sureleri.npz, 03_yakinsama.csv, 03_gruplar.csv, 03_alan_p90.csv
  05_tekrarlar.csv,        05_yakinsama.csv, 05_gruplar.csv
  examples/monte_carlo_yakinsama.png

Kullanim:
    python src/09_monte_carlo_yakinsama.py --bolum 03            # ~10 dk
    python src/09_monte_carlo_yakinsama.py --bolum 05            # ~3-4 saat
    python src/09_monte_carlo_yakinsama.py --bolum rapor         # yalnizca tablo/grafik
"""

import argparse
import importlib.util
import sys
import time
from pathlib import Path

import matplotlib
import matplotlib.ticker
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.stats import norm

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

PROJE = Path(__file__).resolve().parent.parent
CIKTI = PROJE / "data" / "processed" / "monte_carlo"
ORNEK = PROJE / "examples"
N_MERDIVEN = [300, 500, 1000, 2000, 5000]
BOOTSTRAP = 1000
GUVEN = 0.95
Z = norm.ppf(0.5 + GUVEN / 2)


def log(msg):
    print(msg, flush=True)


def modul(dosya, ad):
    spec = importlib.util.spec_from_file_location(ad, PROJE / "src" / dosya)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(PROJE / "src"))
    spec.loader.exec_module(m)
    return m


# -----------------------------------------------------------------
# ISTATISTIK YARDIMCILARI
# -----------------------------------------------------------------
def ort_ga(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    m = x.mean()
    se = x.std(ddof=1) / np.sqrt(len(x))
    return m, m - Z * se, m + Z * se


def wilson(k, n):
    p = k / n
    d = 1 + Z ** 2 / n
    merkez = (p + Z ** 2 / (2 * n)) / d
    yari = Z * np.sqrt(p * (1 - p) / n + Z ** 2 / (4 * n ** 2)) / d
    return p, max(0.0, merkez - yari), min(1.0, merkez + yari)


def bootstrap_ga(x, fonk, rng, b=BOOTSTRAP):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    deger = fonk(x)
    idx = rng.integers(0, len(x), size=(b, len(x)))
    orn = np.array([fonk(x[i]) for i in idx])
    lo, hi = np.percentile(orn, [100 * (1 - GUVEN) / 2, 100 * (1 + GUVEN) / 2])
    return deger, lo, hi


def var(x, q):
    return np.percentile(x, q)


def cvar_ust(x, q=95):
    """En kotu (%100-q) kuyrugun ortalamasi (buyuk = kotu)."""
    esik = np.percentile(x, q)
    return x[x >= esik].mean()


def cvar_alt(x, q=5):
    """En kotu q% kuyrugun ortalamasi (kucuk = kotu)."""
    esik = np.percentile(x, q)
    return x[x <= esik].mean()


# -----------------------------------------------------------------
# BOLUM A - 03 ROTA ERISILEBILIRLIGI
# -----------------------------------------------------------------
def bolum_a_kos(n_max, tohum):
    rota = modul("03_kadikoy_rota_analizi.py", "rota")
    dugum, kenar = rota.yol_agini_hazirla()
    kenar = rota.kenarlara_risk_ata(kenar)
    tesis, alan = rota.tesisleri_bagla(dugum)
    k, idx = rota.tekil_kenarlar(kenar, dugum)
    alan = alan[alan["dogrulandi"]].reset_index(drop=True)

    itf = sorted({idx[d] for d in tesis.loc[tesis["tur"] == "itfaiye", "dugum"]})
    has = sorted({idx[d] for d in tesis.loc[tesis["tur"] == "hastane", "dugum"]})
    aday = [[idx[n] for n in l] for l in alan["erisim_dugumleri"]]
    uz = max(map(len, aday))
    pad = np.array([l + [l[0]] * (uz - len(l)) for l in aday])   # tekrarla doldur

    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    w = k["sure_sn"].to_numpy() + 0.01
    p = k["p_kapanma"].to_numpy()
    n = len(dugum)

    def alan_sureleri(acik):
        M = csr_matrix((w[acik], (a[acik], b[acik])), shape=(n, n))
        di = dijkstra(M, directed=False, indices=itf, min_only=True)
        dh = dijkstra(M, directed=False, indices=has, min_only=True)
        return di[pad].min(axis=1) / 60, dh[pad].min(axis=1) / 60

    taban_i, taban_h = alan_sureleri(np.ones(len(k), bool))
    rng = np.random.default_rng(tohum)
    T_i = np.empty((n_max, len(alan)), np.float32)
    T_h = np.empty((n_max, len(alan)), np.float32)
    bas = time.time()
    for s in range(n_max):
        acik = rota.kapanma_ornekle(rng, k)
        T_i[s], T_h[s] = alan_sureleri(acik)
        if (s + 1) % 500 == 0:
            log(f"   {s + 1}/{n_max} senaryo ({time.time() - bas:.0f} sn)")
    np.savez_compressed(CIKTI / "03_senaryo_sureleri.npz", itfaiye=T_i, hastane=T_h,
                        taban_itfaiye=taban_i, taban_hastane=taban_h,
                        alan=alan["ad"].to_numpy(), mahalle=alan["mahalle"].to_numpy())


def bolum_a_olcumler(T, N, rng):
    X = T[:N].astype(float)
    sonlu = np.isfinite(X)
    # senaryo bazinda: ulasilabilen alanlarin ortalamasi / medyani
    s_ort = np.array([x[np.isfinite(x)].mean() for x in X])
    s_med = np.array([np.median(x[np.isfinite(x)]) for x in X])
    o = {"N": N}
    o["ort_sure_dk"], o["ort_sure_ga_alt"], o["ort_sure_ga_ust"] = ort_ga(s_ort)
    o["medyan_sure_dk"], o["medyan_ga_alt"], o["medyan_ga_ust"] = bootstrap_ga(
        s_med, np.median, rng)
    o["havuz_medyan_dk"] = float(np.median(X[sonlu]))
    o["havuz_p95_dk"] = float(np.percentile(X[sonlu], 95))
    o["ulasilamaz_p"], o["ulasilamaz_ga_alt"], o["ulasilamaz_ga_ust"] = wilson(
        int((~sonlu).sum()), X.size)
    o["var95_dk"], o["var95_ga_alt"], o["var95_ga_ust"] = bootstrap_ga(
        s_ort, lambda x: var(x, 95), rng)
    o["cvar95_dk"], o["cvar95_ga_alt"], o["cvar95_ga_ust"] = bootstrap_ga(
        s_ort, cvar_ust, rng)
    # en kotu %5 senaryoda en kotu alan
    s_max = np.array([x[np.isfinite(x)].max() for x in X])
    o["en_kotu5_en_kotu_alan_dk"] = cvar_ust(s_max)
    return o


def gruplar(T_veya_seri, olc_fonk, etiket):
    satir = []
    toplam = len(T_veya_seri)
    for N in N_MERDIVEN[:-1]:
        g = toplam // N
        for i in range(g):
            parca = T_veya_seri[i * N:(i + 1) * N]
            satir.append({"N": N, "grup": i, **olc_fonk(parca)})
    return pd.DataFrame(satir).assign(bolum=etiket)


def bolum_a_rapor():
    v = np.load(CIKTI / "03_senaryo_sureleri.npz", allow_pickle=True)
    rng = np.random.default_rng(1)
    sonuc = []
    for tur in ("itfaiye", "hastane"):
        T = v[tur]
        n_max = len(T)
        for N in [n for n in N_MERDIVEN if n <= n_max]:
            sonuc.append({"hedef": tur, **bolum_a_olcumler(T, N, rng)})
    y = pd.DataFrame(sonuc)
    y.to_csv(CIKTI / "03_yakinsama.csv", index=False, encoding="utf-8-sig")

    def hizli(parca):
        X = parca.astype(float)
        s_ort = np.array([x[np.isfinite(x)].mean() for x in X])
        return {"ort_sure_dk": s_ort.mean(), "cvar95_dk": cvar_ust(s_ort),
                "ulasilamaz_p": float((~np.isfinite(X)).mean())}
    g = gruplar(v["itfaiye"], hizli, "03_itfaiye")
    g.to_csv(CIKTI / "03_gruplar.csv", index=False, encoding="utf-8-sig")

    # Alan bazinda p90 kararliligi (haritadaki renkler buna dayaniyor)
    T = v["itfaiye"].astype(float)
    ref = np.percentile(T, 90, axis=0, method="higher")
    satir = []
    for N in [n for n in N_MERDIVEN if n <= len(T)]:
        p90 = np.percentile(T[:N], 90, axis=0, method="higher")
        fark = np.abs(np.where(np.isfinite(p90) & np.isfinite(ref), p90 - ref, 0))
        renk_ref = np.digitize(ref, [4, 7])
        renk_n = np.digitize(p90, [4, 7])
        satir.append({"N": N, "p90_ort_mutlak_fark_dk": fark.mean(),
                      "p90_maks_mutlak_fark_dk": fark.max(),
                      "harita_rengi_degisen_alan": int((renk_ref != renk_n).sum())})
    pd.DataFrame(satir).to_csv(CIKTI / "03_alan_p90.csv", index=False, encoding="utf-8-sig")
    return y, g, pd.DataFrame(satir)


# -----------------------------------------------------------------
# BOLUM B - 05 DAGITIM SIMULASYONU
# -----------------------------------------------------------------
def bolum_b_kos(n_max, tohum, politika, kapasite):
    dag = modul("05_kadikoy_dagitim_simulasyonu.py", "dag")
    istasyon, mah, mah_dugum, k, idx, dugum, agir_payi = dag.hazirla(None)
    ist_dugum = istasyon["dugum"].map(idx).to_numpy()
    a, b = k["a"].to_numpy(), k["b"].to_numpy()
    w = k["sure_sn"].to_numpy() + 0.01
    w_yaya = k["length"].to_numpy() / dag.ENKAZ_YURUME_HIZI_MS + 0.01
    p = k["p_kapanma"].to_numpy()
    kadikoy = set(mah.index[mah["ilce"] == dag.ILCE])
    rng = np.random.default_rng(tohum)    # 05 ana kosusuyla ayni tohum ve sira
    kayit = []
    yol = CIKTI / "05_tekrarlar.csv"
    bas = time.time()
    for r in range(n_max):
        acik = dag.rota_mod.kapanma_ornekle(rng, k)
        M = csr_matrix((np.where(acik, w, w_yaya), (a, b)), shape=(len(dugum), len(dugum)))
        olay = dag.olaylari_uret(rng, mah, mah_dugum, agir_payi)
        benzersiz, satir = np.unique(olay["dugum"], return_inverse=True)
        D = dijkstra(M, directed=False, indices=benzersiz)
        ekipler = dag.ekip_sayilari(rng, istasyon)
        v = dag.simule_et(olay, satir, D, ist_dugum, ekipler, politika, kapasite)
        kad = np.isin(olay["mahalle"], list(kadikoy))
        cok = kad & (olay["oncelik"] == 1)
        vc = v[cok]
        sonlu = vc[np.isfinite(vc)]
        kayit.append({"tekrar": r, "olay_cok_agir": int(cok.sum()),
                      "cok_agir_72s": float((vc <= 72).mean()),
                      "cok_agir_24s": float((vc <= 24).mean()),
                      "cok_agir_medyan_saat": float(np.median(vc)),
                      "cok_agir_ort_saat": float(sonlu.mean()) if sonlu.size else np.nan,
                      "cok_agir_ulasilamaz": float(np.isinf(vc).mean()),
                      "tum_72s": float((v[kad] <= 72).mean())})
        if (r + 1) % 50 == 0 or r + 1 == n_max:
            pd.DataFrame(kayit).to_csv(yol, index=False, encoding="utf-8-sig")
            hiz = (time.time() - bas) / (r + 1)
            log(f"   {r + 1}/{n_max} tekrar ({hiz:.1f} sn/tekrar, kalan "
                f"~{hiz * (n_max - r - 1) / 60:.0f} dk)")


def bolum_b_olcumler(d, N, rng):
    x = d.iloc[:N]
    o = {"N": N}
    c = x["cok_agir_72s"].to_numpy()
    o["cok_agir_72s_ort"], o["cok_agir_72s_ga_alt"], o["cok_agir_72s_ga_ust"] = ort_ga(c)
    o["cok_agir_72s_medyan"], o["cok_agir_72s_med_ga_alt"], o["cok_agir_72s_med_ga_ust"] = \
        bootstrap_ga(c, np.median, rng)
    o["en_kotu5_p05"], o["en_kotu5_p05_ga_alt"], o["en_kotu5_p05_ga_ust"] = \
        bootstrap_ga(c, lambda z: var(z, 5), rng)
    o["en_kotu5_ort"], o["en_kotu5_ort_ga_alt"], o["en_kotu5_ort_ga_ust"] = \
        bootstrap_ga(c, cvar_alt, rng)
    m = x["cok_agir_ort_saat"].to_numpy()
    o["ilk_ulasma_ort_saat"], o["ilk_ulasma_ort_ga_alt"], o["ilk_ulasma_ort_ga_ust"] = ort_ga(m)
    md = x["cok_agir_medyan_saat"].to_numpy()
    o["ilk_ulasma_medyan_saat"], o["ilk_ulasma_med_ga_alt"], o["ilk_ulasma_med_ga_ust"] = \
        bootstrap_ga(md, np.median, rng)
    o["en_kotu5_medyan_ulasma_saat"] = cvar_ust(md[np.isfinite(md)])
    toplam_olay = x["olay_cok_agir"].sum()
    ulasilamaz = (x["cok_agir_ulasilamaz"] * x["olay_cok_agir"]).sum()
    o["ulasilamaz_p"], o["ulasilamaz_ga_alt"], o["ulasilamaz_ga_ust"] = wilson(
        int(round(ulasilamaz)), int(toplam_olay))
    return o


def bolum_b_rapor():
    d = pd.read_csv(CIKTI / "05_tekrarlar.csv", encoding="utf-8-sig")
    rng = np.random.default_rng(2)
    y = pd.DataFrame([bolum_b_olcumler(d, N, rng) for N in [100] + N_MERDIVEN
                      if N <= len(d)])
    y.to_csv(CIKTI / "05_yakinsama.csv", index=False, encoding="utf-8-sig")

    def hizli(parca):
        c = parca["cok_agir_72s"].to_numpy()
        return {"cok_agir_72s_ort": c.mean(), "en_kotu5_ort": cvar_alt(c),
                "ilk_ulasma_medyan_saat": float(np.median(parca["cok_agir_medyan_saat"]))}
    g = gruplar(d, hizli, "05")
    g.to_csv(CIKTI / "05_gruplar.csv", index=False, encoding="utf-8-sig")
    return y, g, len(d)


# -----------------------------------------------------------------
# GRAFIK
# -----------------------------------------------------------------
def ciz(ya, ga, yb, gb):
    paneller = []
    if ya is not None:
        yi = ya[ya["hedef"] == "itfaiye"]
        paneller += [
            (yi, ga, "ort_sure_dk", "ort_sure_ga_alt", "ort_sure_ga_ust",
             "Toplanma alanlarına itfaiye\nortalama ulaşım süresi (dk)", 1),
            (yi, ga, "cvar95_dk", "cvar95_ga_alt", "cvar95_ga_ust",
             "En kötü %5 senaryonun ortalaması\n(CVaR95, dk)", 1),
            (yi, ga, "ulasilamaz_p", "ulasilamaz_ga_alt", "ulasilamaz_ga_ust",
             "Araçla ulaşılamama olasılığı (%)", 100)]
    if yb is not None:
        paneller += [
            (yb, gb, "cok_agir_72s_ort", "cok_agir_72s_ga_alt", "cok_agir_72s_ga_ust",
             "Dağıtım: çok ağır hasarlılara\n72 saatte ulaşma, ortalama (%)", 100),
            (yb, gb, "en_kotu5_ort", "en_kotu5_ort_ga_alt", "en_kotu5_ort_ga_ust",
             "Dağıtım: en kötü %5 tekrarın\nortalaması (%)", 100),
            (yb, gb, "ilk_ulasma_medyan_saat", "ilk_ulasma_med_ga_alt",
             "ilk_ulasma_med_ga_ust", "Dağıtım: çok ağır hasarlılara\nmedyan ilk ulaşma (saat)", 1)]
    if not paneller:
        return
    sutun = 3
    satir = int(np.ceil(len(paneller) / sutun))
    fig, eksen = plt.subplots(satir, sutun, figsize=(15, 4.3 * satir))
    eksen = np.atleast_1d(eksen).ravel()
    for ax, (y, g, m, lo, hi, baslik, k) in zip(eksen, paneller):
        ax.fill_between(y["N"], y[lo] * k, y[hi] * k, color="#9ecae1", alpha=0.6,
                        label="%95 güven aralığı (ilk N)")
        ax.plot(y["N"], y[m] * k, "o-", color="#08519c", label="tahmin (ilk N)")
        if g is not None and m in g:
            ax.scatter(g["N"], g[m] * k, s=10, color="#e6550d", alpha=0.5,
                       label="ayrık gruplar (ampirik oynaklık)", zorder=3)
        ax.axhline(y[m].iloc[-1] * k, color="#555", ls=":", lw=1)
        ax.set_xscale("log")
        ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
        ax.set_xticks(y["N"])
        ax.set_xticklabels([f"{int(n):,}".replace(",", ".") for n in y["N"]], fontsize=8)
        ax.set_title(baslik, fontsize=10)
        ax.set_xlabel("Senaryo / tekrar sayısı (N)")
        ax.grid(alpha=0.3)
    for ax in eksen[len(paneller):]:
        ax.axis("off")
    eksen[0].legend(fontsize=7, loc="best")
    fig.suptitle("Monte Carlo yakınsaması – sonuçlar N arttıkça kararlı hale geliyor mu?",
                 fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    yol = ORNEK / "monte_carlo_yakinsama.png"
    fig.savefig(yol, dpi=130)
    plt.close(fig)
    log(f"   Grafik: {yol.relative_to(PROJE)}")


def yazdir_a(y, g, p):
    log("\n=== A) ROTA ERISILEBILIRLIGI (138 dogrulanmis toplanma alani) ===")
    for tur, yy in y.groupby("hedef", sort=False):
        log(f"  {tur}:")
        for _, r in yy.iterrows():
            log(f"    N={int(r['N']):5d} | ort {r['ort_sure_dk']:.3f} dk "
                f"[{r['ort_sure_ga_alt']:.3f}-{r['ort_sure_ga_ust']:.3f}] | medyan "
                f"{r['medyan_sure_dk']:.3f} [{r['medyan_ga_alt']:.3f}-{r['medyan_ga_ust']:.3f}]"
                f" | ulasilamaz %{100 * r['ulasilamaz_p']:.3f} "
                f"[{100 * r['ulasilamaz_ga_alt']:.3f}-{100 * r['ulasilamaz_ga_ust']:.3f}]"
                f" | VaR95 {r['var95_dk']:.3f} | CVaR95 {r['cvar95_dk']:.3f} "
                f"[{r['cvar95_ga_alt']:.3f}-{r['cvar95_ga_ust']:.3f}] | en kotu %5 senaryoda "
                f"en kotu alan {r['en_kotu5_en_kotu_alan_dk']:.2f} dk")
    log("  Ayrik gruplar (itfaiye; gruplar arasi en dusuk-en yuksek):")
    for N, gg in g.groupby("N"):
        log(f"    N={N:5d} ({len(gg):2d} grup) | ort {gg['ort_sure_dk'].min():.3f}-"
            f"{gg['ort_sure_dk'].max():.3f} | CVaR95 {gg['cvar95_dk'].min():.3f}-"
            f"{gg['cvar95_dk'].max():.3f} | ulasilamaz %{100 * gg['ulasilamaz_p'].min():.3f}-"
            f"{100 * gg['ulasilamaz_p'].max():.3f}")
    log("  Alan bazinda p90 (haritadaki renkler) - en buyuk N ile fark:")
    log(p.round(3).to_string(index=False))


def yazdir_b(y, g, n):
    log(f"\n=== B) DAGITIM SIMULASYONU ({n} tekrar; Kadikoy, izinli + en agir once) ===")
    for _, r in y.iterrows():
        log(f"    N={int(r['N']):5d} | 72s ort %{100 * r['cok_agir_72s_ort']:.2f} "
            f"[{100 * r['cok_agir_72s_ga_alt']:.2f}-{100 * r['cok_agir_72s_ga_ust']:.2f}] | "
            f"medyan %{100 * r['cok_agir_72s_medyan']:.2f} | en kotu %5: p05 "
            f"%{100 * r['en_kotu5_p05']:.2f}, ort %{100 * r['en_kotu5_ort']:.2f} "
            f"[{100 * r['en_kotu5_ort_ga_alt']:.2f}-{100 * r['en_kotu5_ort_ga_ust']:.2f}] | "
            f"ilk ulasma ort {r['ilk_ulasma_ort_saat']:.1f} sa, medyan "
            f"{r['ilk_ulasma_medyan_saat']:.1f} [{r['ilk_ulasma_med_ga_alt']:.1f}-"
            f"{r['ilk_ulasma_med_ga_ust']:.1f}] | ulasilamaz %{100 * r['ulasilamaz_p']:.3f}")
    if len(g):
        log("  Ayrik gruplar (en dusuk-en yuksek):")
        for N, gg in g.groupby("N"):
            log(f"    N={N:5d} ({len(gg):2d} grup) | 72s ort %{100 * gg['cok_agir_72s_ort'].min():.2f}"
                f"-%{100 * gg['cok_agir_72s_ort'].max():.2f} | en kotu %5 "
                f"%{100 * gg['en_kotu5_ort'].min():.2f}-%{100 * gg['en_kotu5_ort'].max():.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bolum", choices=["03", "05", "hepsi", "rapor"], default="hepsi")
    ap.add_argument("--n-03", type=int, default=5000)
    ap.add_argument("--n-05", type=int, default=5000)
    ap.add_argument("--tohum-03", type=int, default=42)      # 03 ile ayni
    ap.add_argument("--tohum-05", type=int, default=2026)    # 05 ile ayni
    args = ap.parse_args()
    CIKTI.mkdir(parents=True, exist_ok=True)

    if args.bolum in ("03", "hepsi"):
        log(f"A) 03 rota erisilebilirligi: {args.n_03} senaryo")
        bolum_a_kos(args.n_03, args.tohum_03)
    if args.bolum in ("05", "hepsi"):
        log(f"B) 05 dagitim simulasyonu: {args.n_05} tekrar")
        bolum_b_kos(args.n_05, args.tohum_05, "en_agir_once", "izinli_cagrisi")

    ya = ga = pa = yb = gb = None
    if (CIKTI / "03_senaryo_sureleri.npz").exists():
        ya, ga, pa = bolum_a_rapor()
        yazdir_a(ya, ga, pa)
    if (CIKTI / "05_tekrarlar.csv").exists():
        yb, gb, n = bolum_b_rapor()
        yazdir_b(yb, gb, n)
    ciz(ya, ga, yb, gb)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
