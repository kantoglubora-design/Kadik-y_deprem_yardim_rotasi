# -*- coding: utf-8 -*-
"""
07 - TSUNAMI SENARYOLARININ KARSILASTIRILMASI (tsunami yok / PIN / LSBC / LSY)

Onceden calistirilmis olmali:
  python src/06_tsunami_taskin.py
  python src/03_kadikoy_rota_analizi.py [--tsunami PIN|LSBC|LSY]
  python src/05_kadikoy_dagitim_simulasyonu.py [--tsunami PIN|LSBC|LSY]

Ciktilar:
  data/processed/tsunami/karsilastirma_mahalle_erisim.csv   itfaiye erisimi
  data/processed/tsunami/karsilastirma_dagitim.csv          dagitim simulasyonu
  data/processed/tsunami/karsilastirma_deniz_takviye.csv    Bostanci vb. deniz etkisi
  examples/kadikoy_tsunami_haritasi.html
"""

import importlib.util
import sys
from pathlib import Path

import folium
import geopandas as gpd
import pandas as pd

PROJE = Path(__file__).resolve().parent.parent
PROC = PROJE / "data" / "processed"
TSU = PROC / "tsunami"
ORNEK = PROJE / "examples"
SENARYOLAR = [None, "PIN", "LSBC", "LSY"]
KIYI = ["Fenerbahçe", "Zühtüpaşa", "Caddebostan", "Suadiye", "Bostancı", "Osmanağa",
        "Caferağa", "Rasimpaşa"]


def ad(s):
    return "tsunami yok" if s is None else s


def sonek(s):
    return "" if s is None else f"_tsunami_{s}"


def oku(yol):
    return pd.read_csv(yol, encoding="utf-8-sig") if yol.exists() else None


def log(msg):
    print(msg, flush=True)


def erisim_karsilastir():
    satir = []
    for s in SENARYOLAR:
        d = oku(PROC / f"kadikoy_mahalle_erisim{sonek(s)}.csv")
        if d is None:
            log(f"   ! {ad(s)}: 03 ciktisi yok, atlandi")
            continue
        d = d[["mahalle", "itf_medyan_dk", "itf_p90_dk", "itf_esik_ici_olasilik",
               "has_medyan_dk"]].assign(senaryo=ad(s))
        satir.append(d)
    t = pd.concat(satir)
    t.to_csv(TSU / "karsilastirma_mahalle_erisim.csv", index=False, encoding="utf-8-sig")
    p = t.pivot(index="mahalle", columns="senaryo", values="itf_esik_ici_olasilik")
    p = p[[c for c in map(ad, SENARYOLAR) if c in p]].loc[[m for m in KIYI if m in p.index]]
    log("\n=== KIYI MAHALLELERI: itfaiyenin <=10 dk ulasma olasiligi ===")
    log((p * 100).round(0).astype("Int64").astype(str).radd("%").to_string())


# Dagitim simulasyonu varyantlari: (etiket, dosya eki)
DAGITIM_VARYANTLARI = [("tsunami yok", "")] + [
    v for s in ["PIN", "LSBC", "LSY"] for v in
    [(f"{s} yol", f"_tsunami_{s}"), (f"{s} yol+bina", f"_tsunami_{s}_bina")]] + [
    ("LSY yol+bina (düşük kırılg.)", "_tsunami_LSY_bina_dusuk"),
    ("LSY yol+bina (yüksek kırılg.)", "_tsunami_LSY_bina_yuksek")]


def dagitim_karsilastir():
    anahtarlar = [("nobetci", "en_agir_once"), ("izinli_cagrisi", "en_agir_once"),
                  ("dis_takviye", "en_agir_once"), ("deniz_takviye", "en_agir_once")]
    satir = []
    for etiket, ek in DAGITIM_VARYANTLARI:
        d = oku(PROC / f"kadikoy_dagitim_ozet{ek}.csv")
        if d is None:
            log(f"   ! {etiket}: 05 ciktisi yok ({ek or 'eksiz'}), atlandi")
            continue
        for kap, pol in anahtarlar:
            r = d[(d["kapasite"] == kap) & (d["politika"] == pol)]
            if r.empty:
                continue
            r = r.iloc[0]
            satir.append({
                "varyant": etiket, "kapasite": kap, "politika": pol,
                "cok_agir_24s": r["kadikoy_cok_agir_24s_oran_ort"],
                "cok_agir_72s": r["kadikoy_cok_agir_72s_oran_ort"],
                "cok_agir_medyan_saat": r["kadikoy_cok_agir_medyan_saat_ort"],
                "tum_72s": r["kadikoy_72s_oran_ort"],
                "tsunami_cok_agir_72s": r.get("kadikoy_tsunami_cok_agir_72s_oran_ort"),
                "deprem_cok_agir_72s": r.get("kadikoy_deprem_cok_agir_72s_oran_ort")})
    t = pd.DataFrame(satir)
    t.to_csv(TSU / "karsilastirma_dagitim.csv", index=False, encoding="utf-8-sig")
    log("\n=== DAGITIM SIMULASYONU (en agir once; Kadikoy) ===")
    for kap, g in t.groupby("kapasite", sort=False):
        log(f"  {kap}:")
        for _, r in g.iterrows():
            ek = ""
            if pd.notna(r["tsunami_cok_agir_72s"]):
                ek = (f" | 72s: deprem kaynakli %{100 * r['deprem_cok_agir_72s']:.0f}, "
                      f"tsunami kaynakli %{100 * r['tsunami_cok_agir_72s']:.0f}")
            log(f"    {r['varyant']:30s} cok agir 24s %{100 * r['cok_agir_24s']:.0f}, "
                f"72s %{100 * r['cok_agir_72s']:.0f}, medyan {r['cok_agir_medyan_saat']:.0f} sa"
                f" | tum binalar 72s %{100 * r['tum_72s']:.0f}{ek}")
    olay = []
    for etiket, ek in DAGITIM_VARYANTLARI:
        d = oku(PROC / f"kadikoy_dagitim_ozet{ek}.csv")
        if d is not None and "kadikoy_tsunami_cok_agir_72s_oran_ort" in d:
            olay.append(etiket)
    bina = oku(TSU / "bina_hasari.csv")
    if bina is not None:
        log("\n=== TSUNAMI BINA HASARI (beklenen; 06 ciktisi) ===")
        log(bina.groupby(["senaryo", "kirilganlik"], sort=False)[
            ["suyla_temas_bina", "beklenen_yikilma", "beklenen_agir_yikilmayan"]].sum()
            .round(0).to_string())

    satir = []
    for s in SENARYOLAR:
        d = oku(PROC / f"kadikoy_dagitim_mahalle{sonek(s)}.csv")
        if d is None or "medyan_saat_deniz_takviye" not in d:
            continue
        for _, r in d.iterrows():
            satir.append({"senaryo": ad(s), "mahalle": r["mahalle"],
                          "kara_medyan_saat": r["medyan_saat_dis_takviye"],
                          "deniz_medyan_saat": r["medyan_saat_deniz_takviye"]})
    t = pd.DataFrame(satir)
    t["deniz_kazanci_saat"] = t["kara_medyan_saat"] - t["deniz_medyan_saat"]
    t.to_csv(TSU / "karsilastirma_deniz_takviye.csv", index=False, encoding="utf-8-sig")
    log("\n=== DENIZ TAKVIYESININ KAZANCI (kara - deniz medyan ilk ulasma, saat; "
        "pozitif = deniz daha iyi) ===")
    p = t.pivot(index="mahalle", columns="senaryo", values="deniz_kazanci_saat")
    p = p[[c for c in map(ad, SENARYOLAR) if c in p]]
    log(p.loc[["Bostancı", "Kozyatağı", "Suadiye", "Caddebostan", "Fenerbahçe",
               "Merdivenköy", "Erenköy"]].round(1).to_string())


def harita():
    ts_spec = importlib.util.spec_from_file_location("ts", PROJE / "src" /
                                                     "06_tsunami_taskin.py")
    ts = importlib.util.module_from_spec(ts_spec)
    ts_spec.loader.exec_module(ts)
    mar = oku(TSU / "maruziyet.csv")
    ilce = gpd.read_file(PROJE / "data" / "raw" / "osm" / "istanbul_ilceler.geojson")
    kad = ilce[ilce["ilce"] == "Kadıköy"].geometry.iloc[0]
    m = folium.Map(location=[40.978, 29.055], zoom_start=14, tiles="OpenStreetMap",
                   control_scale=True)
    folium.GeoJson(kad.__geo_interface__, name="Kadıköy sınırı",
                   style_function=lambda _: {"fill": False, "color": "#000",
                                             "weight": 2}).add_to(m)
    renk = {"PIN": "#6baed6", "LSBC": "#3182bd", "LSY": "#08519c"}
    for s in ["LSY", "LSBC", "PIN"]:
        a = gpd.read_file(TSU / f"kadikoy_tsunami_alani_{s}.geojson")
        folium.GeoJson(a.to_json(), name=f"Su basma alanı – {s} ({ts.SENARYO_ACIKLAMA[s]})",
                       show=(s == "PIN"),
                       style_function=lambda _, c=renk[s]: {
                           "fillColor": c, "color": c, "weight": 1,
                           "fillOpacity": 0.45}).add_to(m)

    yol = PROC / "kadikoy_yol_kapanma_tsunami_PIN.geojson"
    if yol.exists():
        y = gpd.read_file(yol)
        y = y[y["p_tsunami"] >= 0.3]
        fg = folium.FeatureGroup(name="Tsunami nedeniyle kapanma olasılığı ≥%30 (PIN)")
        folium.GeoJson(y[["p_tsunami", "tsunami_derinlik", "geometry"]].to_json(),
                       style_function=lambda _: {"color": "#d7301f", "weight": 4},
                       tooltip=folium.GeoJsonTooltip(["tsunami_derinlik", "p_tsunami"],
                                                     aliases=["Su derinliği (m)",
                                                              "Kapanma olasılığı"])
                       ).add_to(fg)
        fg.add_to(m)

    tesis = gpd.read_file(PROC / "kadikoy_mudahale_tesisleri.geojson")
    fg = folium.FeatureGroup(name="İtfaiye ve hastaneler")
    for _, r in tesis[tesis["tur"].isin(["itfaiye", "hastane"])].iterrows():
        bil = mar[(mar["ad"] == r["ad"])] if mar is not None else pd.DataFrame()
        ek = "".join(f"<br>{x['senaryo']}: " + (f"{x['derinlik_m']} m su" if x["derinlik_m"] > 0
                                                 else f"taşkına {x['taskina_mesafe_m']:.0f} m")
                     for _, x in bil.iterrows())
        folium.Marker([r.geometry.y, r.geometry.x], tooltip=r["ad"],
                      popup=folium.Popup(f"<b>{r['ad']}</b>{ek or '<br>Taşkın alanı dışında'}",
                                         max_width=280),
                      icon=folium.Icon(color="red" if r["tur"] == "itfaiye" else "blue",
                                       icon="fire-extinguisher" if r["tur"] == "itfaiye"
                                       else "h-square", prefix="fa")).add_to(fg)
    fg.add_to(m)

    dag_spec = importlib.util.spec_from_file_location("dag", PROJE / "src" /
                                                      "05_kadikoy_dagitim_simulasyonu.py")
    dag = importlib.util.module_from_spec(dag_spec)
    dag_spec.loader.exec_module(dag)
    fg = folium.FeatureGroup(name="İskeleler (tsunamide kullanılamama olasılığı)")
    for isim, (lat, lon) in dag.ISKELELER.items():
        bil = mar[(mar["tur"] == "iskele") & (mar["ad"] == isim)]
        satirlar = "".join(
            f"<br>{x['senaryo']}: {x['derinlik_m']} m su → hasar %{100 * x['hasar_olasiligi']:.0f}"
            f" (deprem payı ile %{100 * (1 - (1 - dag.ISKELE_KULLANILAMAZ_P) * (1 - x['hasar_olasiligi'])):.0f})"
            for _, x in bil.iterrows())
        folium.Marker([lat, lon], tooltip=isim,
                      popup=folium.Popup(f"<b>{isim}</b><br>Tsunami yok: "
                                         f"%{100 * dag.ISKELE_KULLANILAMAZ_P:.0f}{satirlar}",
                                         max_width=300),
                      icon=folium.Icon(color="darkblue", icon="ship", prefix="fa")).add_to(fg)
    fg.add_to(m)

    alan = gpd.read_file(PROC / "kadikoy_toplanma_alanlari.geojson")
    etk = mar[mar["tur"] == "toplanma_alani"] if mar is not None else pd.DataFrame()
    fg = folium.FeatureGroup(name="Toplanma alanları (taşkında / yakınında olanlar turuncu)")
    for _, r in alan.iterrows():
        anahtar = f"{r['ad']} ({r['mahalle']})"
        b = etk[etk["ad"] == anahtar]
        ek = "".join(f"<br>{x['senaryo']}: " + (f"{x['derinlik_m']} m su" if x["derinlik_m"] > 0
                                                 else f"taşkına {x['taskina_mesafe_m']:.0f} m")
                     for _, x in b.iterrows())
        folium.CircleMarker([r.geometry.y, r.geometry.x], radius=6 if len(b) else 4,
                            color="#333", weight=1, fill=True, fill_opacity=0.9,
                            fill_color="#fd8d3c" if len(b) else "#74c476",
                            tooltip=f"{r['ad']}{' – tsunamiden etkilenebilir' if len(b) else ''}",
                            popup=folium.Popup(f"<b>{r['ad']}</b> ({r['mahalle']}){ek}",
                                               max_width=280)).add_to(fg)
    fg.add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    lejant = """
    <div style="position:fixed;bottom:24px;left:12px;z-index:9999;background:white;
         padding:10px 12px;border:1px solid #999;border-radius:6px;font:12px sans-serif;
         max-width:300px;box-shadow:0 1px 4px rgba(0,0,0,.3)">
      <b>Kadıköy tsunami su basma alanı (yaklaşık)</b><br>
      İBB–ODTÜ (2020) mahalle bazlı su basma alanı ve ortalama derinliklerine kalibre
      edilmiş küvet modeli, Copernicus 30 m yükseklik modeli. Sokak ölçeğinde kesin
      değildir.<br>
      <span style="color:#6baed6">■</span> PIN (sismik)
      <span style="color:#3182bd">■</span> LSBC
      <span style="color:#08519c">■</span> LSY (denizaltı heyelanı)<br>
      <span style="color:#666">src/06_tsunami_taskin.py · src/07_tsunami_karsilastirma.py</span>
    </div>"""
    m.get_root().html.add_child(folium.Element(lejant))
    yol = ORNEK / "kadikoy_tsunami_haritasi.html"
    m.save(yol)
    log(f"\nHarita: {yol.relative_to(PROJE)}")


def main():
    log("=== TSUNAMI: YOL AGI VE MARUZIYET ===")
    y = oku(TSU / "yol_maruziyeti.csv")
    if y is not None:
        log(y.to_string(index=False))
    erisim_karsilastir()
    dagitim_karsilastir()
    harita()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
