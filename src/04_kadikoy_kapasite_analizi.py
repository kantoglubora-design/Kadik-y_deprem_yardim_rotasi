# -*- coding: utf-8 -*-
"""
04 - ITFAIYE ISTASYONU TALEP / KAPASITE ANALIZI (statik, Kadikoy odakli)

Soru: Deprem aninda her itfaiye istasyonunun sorumluluk bolgesinde kac
kurtarma gerektiren bina olacak, istasyonun kac ekibi var ve bu ekipler o
binalarin hepsine en az bir kez ulasmayi ne kadar surede bitirebilir?

Yontem:
  1. Yol agindaki TUM IBB itfaiye istasyonlari (komsu ilceler dahil) alinir.
  2. Her mahalle, normal kosuldaki seyahat suresine gore en yakin istasyona
     atanir (sorumluluk bolgesi). Mahalle suresi = mahalledeki yol
     dugumlerine ortalama sure.
  3. Talep (kurtarma gerektiren bina) = cok agir hasarli + AGIR_PAYI x agir
     hasarli bina (IBB 7.5 Mw senaryosu).
  4. Kapasite (ekip sayisi): IBB yalnizca Istanbul geneli TOPLAMLARI
     yayinliyor (arac, personel, grup/mufreze istasyon sayisi). Istasyon
     basina deger, grup amirliginin mufrezenin GRUP_CARPANI kati kaynaga
     sahip oldugu varsayimiyla dagitilir. Ekip sayisi hem arac hem de
     NOBETTEKI personel ile sinirlanir (kucuk olan gecerli).
  5. Bitirme suresi = talep x KURTARMA_SAAT / ekip; ayrica 72 saatte
     ulasilabilecek bina orani.

Bu STATIK bir analizdir: ekiplerin binalar arasi yolculugu, takviye ekipler,
yangin olaylari ve oncelik kurallari yok. Amac darbogazin buyuklugunu
gostermek; ayrintili olay bazli simulasyon bir sonraki adim.

Girdiler: 00 / 00b / 01 ciktilari (+ 03'teki yol agi fonksiyonlari)
Ciktilar:
  data/processed/kadikoy_istasyon_kapasite.csv
  data/processed/kadikoy_mahalle_istasyon_atama.csv
  examples/kadikoy_kapasite_haritasi.html
"""

import importlib.util
import json
import sys
from pathlib import Path

import folium
import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parametreler import P  # noqa: E402  (data/parametreler.csv)

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
IBB = RAW / "ibb"
PROC = PROJE / "data" / "processed"
ORNEK = PROJE / "examples"
ILCE = "Kadıköy"
UTM = 32635

# -----------------------------------------------------------------
# VARSAYIMLAR (kaynakla kalibre edilmedi; duyarlilik tablosuna bakin)
# -----------------------------------------------------------------
# Kaynak, gerekce ve dusuk/orta/yuksek degerler: data/parametreler.csv
GRUP_CARPANI = P("GRUP_CARPANI")  # grup amirligi = k x mufreze amirligi kaynagi
YANGIN_ARACI_KURTARMA_PAYI = P("YANGIN_ARACI_KURTARMA_PAYI")  # kalani yanginlara;
                                  # deprem sonrasi yanginlara ayrilir
VARDIYA_SAYISI = P("VARDIYA_SAYISI")  # 24/48 duzeni: deprem aninda 1 vardiya gorevde
EKIP_KISI = P("EKIP_KISI")             # bir kurtarma ekibindeki kisi
COK_AGIR_KURTARMA_PAYI = P("COK_AGIR_KURTARMA_PAYI")
AGIR_PAYI = P("AGIR_PAYI")             # agir hasarli binalarin kurtarma gerektiren payi
KURTARMA_SAAT = P("KURTARMA_SAAT")     # bir ekibin bir binada ortalama calisma suresi
CALISMA_SAAT_GUN = P("CALISMA_SAAT_GUN")  # gunde fiilen calisilan saat
EKIP_CARPANI = P("EKIP_CARPANI")       # dogrulama testi; normalde 1
KRITIK_SAAT = 72            # "altin 72 saat"
DUYARLILIK = {"KURTARMA_SAAT": [3, 6, 12], "AGIR_PAYI": [0.0, 0.25, 0.5]}
YAKALAMA_M = 250            # istasyon en yakin yol dugumune bundan uzaksa analiz disi


def log(msg):
    print(msg, flush=True)


def rota_modulu():
    """03 numarali scriptteki yol agi fonksiyonlarini tekrar kullan."""
    yol = PROJE / "src" / "03_kadikoy_rota_analizi.py"
    spec = importlib.util.spec_from_file_location("rota", yol)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def son_yil(df):
    return df.sort_values("Yıl").iloc[-1]


# -----------------------------------------------------------------
# 1) ISTASYON KAPASITESI
# -----------------------------------------------------------------
def istasyon_kapasitesi(ag_alani):
    arac = son_yil(pd.read_excel(IBB / "itfaiye_arac_sayisi.xlsx"))
    ist = son_yil(pd.read_excel(IBB / "itfaiye_istasyon_sayisi.xlsx"))
    per = son_yil(pd.read_excel(IBB / "itfaiye_personel_sayisi.xlsx"))
    kol = {c.strip(): c for c in arac.index}
    yangin = float(arac[kol["Yangına Müdahale Araçları"]])
    kurtarma = float(arac[kol["Kurtarma Araçları"]])
    n_grup, n_muf = float(ist["Grup"]), float(ist["Müfreze"])
    personel = float(per["Profesyonel İtfaiyeci Sayısı"])
    birim = GRUP_CARPANI * n_grup + n_muf
    log(f"   IBB toplamlari: {yangin:.0f} yangin + {kurtarma:.0f} kurtarma araci "
        f"({int(arac['Yıl'])}), {personel:.0f} profesyonel itfaiyeci "
        f"({int(per['Yıl'])}), {n_grup:.0f} grup + {n_muf:.0f} mufreze istasyon "
        f"({int(ist['Yıl'])})")

    f = pd.read_excel(IBB / "itfaiye_istasyonlari_2025.xlsx")
    # DIKKAT: kaynakta Koordinat(Y)=boylam, Koordinat(X)=enlem
    f = gpd.GeoDataFrame(f, geometry=gpd.points_from_xy(f["Koordinat(Y)"],
                                                        f["Koordinat(X)"]), crs=4326)
    f = f[f.within(ag_alani)].copy()
    f["ad"] = f["Birim"].str.replace(r"\s+", " ", regex=True).str.strip()
    f["agirlik"] = np.where(f["Statü"].str.contains("Grup", na=False), GRUP_CARPANI, 1.0)
    f["yangin_araci"] = f["agirlik"] * yangin / birim
    f["kurtarma_araci"] = f["agirlik"] * kurtarma / birim
    f["nobetci_personel"] = f["agirlik"] * personel / birim / VARDIYA_SAYISI
    f["ekip_arac"] = f["kurtarma_araci"] + YANGIN_ARACI_KURTARMA_PAYI * f["yangin_araci"]
    f["ekip_personel"] = f["nobetci_personel"] / EKIP_KISI
    f["ekip"] = np.minimum(f["ekip_arac"], f["ekip_personel"]) * EKIP_CARPANI
    f["ekip_siniri"] = np.where(f["ekip_personel"] < f["ekip_arac"], "personel", "arac")
    return f


# -----------------------------------------------------------------
# 2) SORUMLULUK BOLGELERI
# -----------------------------------------------------------------
def sorumluluk_bolgeleri(rota, istasyon, ag_alani):
    dugum, kenar = rota.yol_agini_hazirla()
    k, idx = rota.tekil_kenarlar(kenar, dugum)
    yak = rota.Yakalayici(dugum)
    istasyon["dugum"], istasyon["yakalama_m"] = yak(istasyon)
    dis = istasyon["yakalama_m"] > YAKALAMA_M
    if dis.any():
        log(f"   Yol agina baglanamayan istasyon: {', '.join(istasyon.loc[dis, 'ad'])}")
    istasyon = istasyon[~dis].reset_index(drop=True)

    M = csr_matrix((k["sure_sn"].to_numpy() + 0.01, (k["a"], k["b"])),
                   shape=(len(dugum), len(dugum)))
    sure = dijkstra(M, directed=False,
                    indices=istasyon["dugum"].map(idx).to_numpy()) / 60  # dk

    risk = gpd.read_file(PROC / "istanbul_mahalle_risk.geojson")
    risk = risk[risk.geometry.notna()]
    # Talep yalnizca yol aginin TAMAMEN icinde kalan mahallelerden sayilir;
    # kismen disarida kalanlar "eksik kapsam" uyarisi icin ayrica izlenir.
    risk["tam_icinde"] = risk.within(ag_alani)
    risk = risk[risk.intersects(ag_alani)].copy()

    dn = gpd.sjoin(dugum[["geometry"]], risk[["geometry"]], how="inner",
                   predicate="within")
    atama, ort_sure = {}, {}
    for mi, grup in dn.groupby("index_right"):
        ii = grup.index.map(idx).to_numpy()
        s = np.where(np.isfinite(sure[:, ii]), sure[:, ii], np.nan)
        ort = np.nanmean(s, axis=1)
        if np.all(np.isnan(ort)):
            continue
        j = int(np.nanargmin(ort))
        atama[mi], ort_sure[mi] = j, ort[j]
    risk["istasyon_i"] = risk.index.map(atama)
    risk["istasyona_sure_dk"] = risk.index.map(ort_sure).astype(float).round(1)
    risk = risk[risk["istasyon_i"].notna()].copy()
    risk["istasyon_i"] = risk["istasyon_i"].astype(int)
    risk["istasyon"] = risk["istasyon_i"].map(istasyon["ad"])

    # Analiz alani DISINDAKI bir istasyon kus ucusu daha yakinsa, mahalleyi
    # gercekte o istasyon karsilar (orn. Maltepe istasyonlari) -> talebe sayma
    tum = pd.read_excel(IBB / "itfaiye_istasyonlari_2025.xlsx")
    tum = gpd.GeoDataFrame(tum, geometry=gpd.points_from_xy(tum["Koordinat(Y)"],
                                                            tum["Koordinat(X)"]),
                           crs=4326).to_crs(UTM)
    tum["ad"] = tum["Birim"].str.replace(r"\s+", " ", regex=True).str.strip()
    dis_ist = tum[~tum["ad"].isin(istasyon["ad"])]
    merkez = risk.to_crs(UTM).geometry.representative_point()
    ic_mesafe = [merkez.iloc[n].distance(istasyon.to_crs(UTM).geometry.iloc[i])
                 for n, i in enumerate(risk["istasyon_i"])]
    dis_mesafe = [dis_ist.distance(p).min() for p in merkez]
    risk["dis_istasyon_daha_yakin"] = np.array(dis_mesafe) < np.array(ic_mesafe)
    return istasyon, risk


# -----------------------------------------------------------------
# 3) TALEP / KAPASITE
# -----------------------------------------------------------------
def talep(df, agir_payi):
    return (COK_AGIR_KURTARMA_PAYI * df["cok_agir_hasarli_bina_sayisi"]
            + agir_payi * df["agir_hasarli_bina_sayisi"])


def bitirme_saati(talep_bina, ekip, kurtarma_saat):
    # Takvim suresi: ekipler gunde yalnizca CALISMA_SAAT_GUN saat calisabilir
    return talep_bina * kurtarma_saat / ekip * 24 / CALISMA_SAAT_GUN


def kapasite_tablosu(istasyon, mah):
    mah = mah.copy()
    mah["talep_bina"] = talep(mah, AGIR_PAYI)
    # Talebe yalnizca: yol aginin tamamen icinde VE alan disi bir istasyona daha
    # yakin olmayan mahalleler girer
    mah["talebe_dahil"] = mah["tam_icinde"] & ~mah["dis_istasyon_daha_yakin"]
    icerde = mah[mah["talebe_dahil"]]
    g = icerde.groupby("istasyon_i").agg(
        mahalle_sayisi=("mahalle", "size"),
        kadikoy_mahalle=("ilce", lambda s: int((s == ILCE).sum())),
        cok_agir=("cok_agir_hasarli_bina_sayisi", "sum"),
        agir=("agir_hasarli_bina_sayisi", "sum"),
        talep_bina=("talep_bina", "sum"),
        can_kaybi=("can_kaybi_sayisi", "sum"),
        agir_yarali=("agir_yarali_sayisi", "sum"))
    eksik = mah[~mah["tam_icinde"] & ~mah["dis_istasyon_daha_yakin"]].groupby(
        "istasyon_i").size().rename("kismi_mahalle")
    t = istasyon.join(g).join(eksik).fillna({"kismi_mahalle": 0, "mahalle_sayisi": 0,
                                             "kadikoy_mahalle": 0, "talep_bina": 0})
    t["bina_basina_ekip"] = (t["talep_bina"] / t["ekip"]).round(1)
    t["bitirme_saat"] = bitirme_saati(t["talep_bina"], t["ekip"], KURTARMA_SAAT).round(0)
    t["kritik_surede_oran"] = np.minimum(
        1, t["ekip"] * KRITIK_SAAT * CALISMA_SAAT_GUN / 24 / KURTARMA_SAAT
        / t["talep_bina"].replace(0, np.nan)).round(3)
    t["talep_eksik_olabilir"] = t["kismi_mahalle"] > 0
    return t, mah


def duyarlilik(t_kad, mah_kad):
    satirlar = []
    ekip = t_kad["ekip"].sum()
    for ks in DUYARLILIK["KURTARMA_SAAT"]:
        for ap in DUYARLILIK["AGIR_PAYI"]:
            tb = talep(mah_kad, ap).sum()
            satirlar.append({"KURTARMA_SAAT": ks, "AGIR_PAYI": ap,
                             "talep_bina": round(tb), "ekip": round(ekip, 1),
                             "bitirme_saat": round(bitirme_saati(tb, ekip, ks)),
                             "72_saatte_oran": round(min(
                                 1, ekip * KRITIK_SAAT * CALISMA_SAAT_GUN / 24 / ks / tb), 2)})
    return pd.DataFrame(satirlar)


# -----------------------------------------------------------------
# 4) HARITA
# -----------------------------------------------------------------
RENKLER = ["#1b9e77", "#d95f02", "#7570b3", "#e7298a", "#66a61e", "#e6ab02",
           "#a6761d", "#1f78b4", "#b2df8a", "#fb9a99", "#cab2d6", "#ffff99"]


def harita(istasyon, mah, ilce_geom):
    merkez = ilce_geom.centroid
    m = folium.Map(location=[merkez.y, merkez.x], zoom_start=13, tiles="OpenStreetMap",
                   control_scale=True)
    renk = {i: RENKLER[n % len(RENKLER)] for n, i in enumerate(istasyon.index)}
    fg = folium.FeatureGroup(name="Sorumluluk bölgeleri (mahalle → en yakın istasyon)")
    for _, r in mah.iterrows():
        s = istasyon.loc[r["istasyon_i"]]
        tip = (f"<b>{r['mahalle']}</b> ({r['ilce']})<br>Sorumlu istasyon: {s['ad']} "
               f"({r['istasyona_sure_dk']} dk)<br>Çok ağır / ağır hasarlı bina: "
               f"{r['cok_agir_hasarli_bina_sayisi']} / {r['agir_hasarli_bina_sayisi']}"
               + ("<br><i>Analiz alanı dışındaki bir istasyona daha yakın: talebe "
                  "dahil edilmedi</i>" if r["dis_istasyon_daha_yakin"] else
                  "<br><i>Yol ağının kenarında: talebe dahil edilmedi</i>"
                  if not r["tam_icinde"] else ""))
        folium.GeoJson(r.geometry.__geo_interface__, tooltip=folium.Tooltip(tip),
                       style_function=lambda _, c=renk[r["istasyon_i"]],
                       t=r["talebe_dahil"]: {"fillColor": c, "color": "#444",
                                           "weight": 1, "fillOpacity": 0.45 if t else 0.12,
                                           "dashArray": None if t else "4,4"}).add_to(fg)
    fg.add_to(m)
    folium.GeoJson(ilce_geom.__geo_interface__, name="Kadıköy sınırı",
                   style_function=lambda _: {"fill": False, "color": "#000",
                                             "weight": 3}).add_to(m)
    fg = folium.FeatureGroup(name="İtfaiye istasyonları")
    for i, s in istasyon.iterrows():
        if s["talep_bina"] > 0:
            pop = (f"<b>{s['ad']}</b> ({s['Statü']})<br>"
                   f"Tahmini ekip: {s['ekip']:.1f} (sınır: {s['ekip_siniri']})<br>"
                   f"Sorumlu mahalle: {int(s['mahalle_sayisi'])} "
                   f"(Kadıköy: {int(s['kadikoy_mahalle'])})<br>"
                   f"Kurtarma gereken bina: {s['talep_bina']:.0f}<br>"
                   f"Hepsine bir kez ulaşma: <b>~{s['bitirme_saat']:.0f} saat "
                   f"({s['bitirme_saat'] / 24:.1f} gün)</b><br>"
                   f"İlk {KRITIK_SAAT} saatte ulaşılabilecek: "
                   f"%{100 * s['kritik_surede_oran']:.0f}"
                   + ("<br><i>Talep eksik olabilir (bölgesi yol ağı dışına "
                      "taşıyor)</i>" if s["talep_eksik_olabilir"] else ""))
        else:
            pop = f"<b>{s['ad']}</b><br>Analiz alanında sorumlu mahallesi yok"
        folium.CircleMarker([s.geometry.y, s.geometry.x],
                            radius=6 + 2 * s["ekip"], color="#000", weight=2,
                            fill=True, fill_color=renk[i], fill_opacity=1,
                            popup=folium.Popup(pop, max_width=300),
                            tooltip=s["ad"]).add_to(fg)
    fg.add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    lejant = f"""
    <div style="position:fixed;bottom:24px;left:12px;z-index:9999;background:white;
         padding:10px 12px;border:1px solid #999;border-radius:6px;font:12px sans-serif;
         max-width:300px;box-shadow:0 1px 4px rgba(0,0,0,.3)">
      <b>İtfaiye talep / kapasite (statik)</b><br>
      Renk = sorumlu istasyon · daire boyutu = tahmini ekip sayısı<br>
      Soluk/kesikli mahalle = talebe dahil değil (yol ağı kenarında veya alan dışı bir istasyona daha yakın)<br>
      Varsayımlar: bina başına {KURTARMA_SAAT:.0f} saat, ağır hasarlıların
      %{100 * AGIR_PAYI:.0f}'i kurtarma ister, 1 vardiya görevde<br>
      <span style="color:#666">src/04_kadikoy_kapasite_analizi.py</span>
    </div>"""
    m.get_root().html.add_child(folium.Element(lejant))
    yol = ORNEK / "kadikoy_kapasite_haritasi.html"
    m.save(yol)
    log(f"   Harita: {yol.relative_to(PROJE)} ({yol.stat().st_size / 1e6:.1f} MB)")


def main():
    rota = rota_modulu()
    meta = json.loads((RAW / "indirme_bilgisi.json").read_text(encoding="utf-8"))
    tampon = meta["yol_agi"]["tampon_m"]
    ilceler = gpd.read_file(RAW / "osm" / "istanbul_ilceler.geojson")
    kad = ilceler[ilceler["ilce"] == ILCE]
    # Analiz alani: indirilen yol agi alani (sinirdaki kesik yollar icin 200 m pay)
    ag_alani = kad.to_crs(UTM).buffer(tampon - 200).to_crs(4326).union_all()

    log("1/4 - Istasyon kapasiteleri tahmin ediliyor...")
    istasyon = istasyon_kapasitesi(ag_alani)
    log(f"   Analiz alaninda {len(istasyon)} IBB itfaiye istasyonu")

    log("2/4 - Mahalleler en yakin istasyona ataniyor (normal kosul suresi)...")
    istasyon, mah = sorumluluk_bolgeleri(rota, istasyon, ag_alani)

    log("3/4 - Talep / kapasite hesaplaniyor...")
    t, mah = kapasite_tablosu(istasyon, mah)
    kad_mah = mah[mah["ilce"] == ILCE]
    kad_ist = t[t.index.isin(kad_mah["istasyon_i"].unique())]

    kol = ["ad", "İlçe", "Statü", "ekip", "ekip_siniri", "mahalle_sayisi",
           "kadikoy_mahalle", "cok_agir", "agir", "talep_bina", "can_kaybi",
           "bina_basina_ekip", "bitirme_saat", "kritik_surede_oran",
           "talep_eksik_olabilir", "yangin_araci", "kurtarma_araci", "nobetci_personel"]
    t[kol].round(2).sort_values("bitirme_saat", ascending=False).to_csv(
        PROC / "kadikoy_istasyon_kapasite.csv", index=False, encoding="utf-8-sig")
    mah[["ilce", "mahalle", "istasyon", "istasyona_sure_dk", "tam_icinde",
         "dis_istasyon_daha_yakin", "talebe_dahil",
         "cok_agir_hasarli_bina_sayisi", "agir_hasarli_bina_sayisi", "talep_bina"]
        ].to_csv(PROC / "kadikoy_mahalle_istasyon_atama.csv", index=False,
                 encoding="utf-8-sig")

    log("4/4 - Harita olusturuluyor...")
    harita(t, mah, kad.geometry.iloc[0])

    # --- Ozet ---
    log("\n=== KADIKOY MAHALLELERINE HIZMET EDEN ISTASYONLAR ===")
    for _, s in kad_ist.sort_values("bitirme_saat", ascending=False).iterrows():
        log(f"  {s['ad'][:30]:30s} {s['Statü'][:6]:6s} ekip {s['ekip']:4.1f} | "
            f"{int(s['mahalle_sayisi']):2d} mahalle (Kadikoy {int(s['kadikoy_mahalle'])})"
            f" | talep {s['talep_bina']:5.0f} bina | ~{s['bitirme_saat']:4.0f} saat "
            f"| 72 saatte %{100 * s['kritik_surede_oran']:.0f}"
            + ("  [talep eksik olabilir]" if s["talep_eksik_olabilir"] else ""))
    log("\n  Kadikoy mahallelerinin atandigi istasyonlar:")
    for ad, g in kad_mah.groupby("istasyon"):
        log(f"    {ad}: {', '.join(sorted(g['mahalle']))}")

    d = duyarlilik(kad_ist, kad_mah)
    log("\n=== DUYARLILIK: yalnizca Kadikoy talebi, Kadikoy'e hizmet eden "
        "istasyonlarin TUM ekipleriyle (iyimser) ===")
    log(d.to_string(index=False))
    d.to_csv(PROC / "kadikoy_kapasite_duyarlilik.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
