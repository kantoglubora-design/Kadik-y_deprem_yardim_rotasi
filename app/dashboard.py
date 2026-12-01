# -*- coding: utf-8 -*-
"""
Kadikoy Deprem Yardim Rotasi - Karar Destek Paneli (Streamlit)

Calistirma (proje kok dizininden):
    python -m streamlit run app/dashboard.py

Agir hesaplar (Monte Carlo, dagitim simulasyonu, dogrulama) src/ altindaki
betiklerle onceden uretilir; panel bu ciktilari okur. Yalnizca iki hesap
canli yapilir:
  * Rota karsilastirmasi (en kisa vs en guvenilir rota + hizli Monte Carlo)
  * Ekip "ya olursa" hesaplayicisi (statik kapasite formulu)
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import altair as alt
import folium
import geopandas as gpd
import numpy as np
import pandas as pd
import streamlit as st
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from streamlit_folium import st_folium

PROJE = Path(__file__).resolve().parent.parent
PROC = PROJE / "data" / "processed"
RAW = PROJE / "data" / "raw"
ORNEK = PROJE / "examples"

st.set_page_config(page_title="Kadıköy Deprem Karar Destek", page_icon="🚒",
                   layout="wide")

# --------------------------------------------------------------------------
# Senaryo tanimlari
# --------------------------------------------------------------------------
SENARYOLAR = {
    "Deprem (İBB Mw 7.5 senaryosu)": None,
    "Deprem + tsunami (PIN — Prens Adaları fayı)": "PIN",
    "Deprem + tsunami (LSBC — Bakırköy kanyonu heyelanı)": "LSBC",
    "Deprem + tsunami (LSY — Yenikapı heyelanı, en kötü)": "LSY",
}
KAPASITE_AD = {
    "nobetci": "Yalnız nöbetçi vardiya",
    "izinli_cagrisi": "İzinli personel çağrılır (+6 sa)",
    "dis_takviye": "Dış takviye (AFAD, +24 sa)",
    "deniz_takviye": "Dış takviye denizden",
}
POLITIKA_AD = {"en_yakin": "En yakın bina önce",
               "en_agir_once": "En ağır hasarlı bina önce"}
VARSAYILAN_KAP, VARSAYILAN_POL = "izinli_cagrisi", "en_agir_once"
ESIK_DK = 10


def ek03(tsu):
    return f"_tsunami_{tsu}" if tsu else ""


def ek05(tsu, bina, kirilganlik):
    if not tsu:
        return ""
    s = f"_tsunami_{tsu}"
    if bina:
        s += "_bina"
        if tsu == "LSY" and kirilganlik != "orta":
            s += f"_{kirilganlik}"
    return s


def yuzde(x, ond=0):
    return "—" if pd.isna(x) else f"%{100 * x:.{ond}f}"


# --------------------------------------------------------------------------
# Veri yukleme (onbellekli)
# --------------------------------------------------------------------------
@st.cache_data
def csv(ad):
    yol = PROC / ad
    return pd.read_csv(yol) if yol.exists() else None


@st.cache_data
def mahalle_poligonlari():
    g = gpd.read_file(PROC / "istanbul_mahalle_risk.geojson")
    g = g[g["ilce"] == "Kadıköy"].to_crs(4326)
    return g[["mahalle", "risk_skoru", "risk_sirasi_istanbul", "toplam_bina",
              "cok_agir_hasarli_bina_sayisi", "agir_hasarli_bina_sayisi",
              "can_kaybi_sayisi", "geometry"]].reset_index(drop=True)


@st.cache_data
def tesisler():
    g = gpd.read_file(PROC / "kadikoy_mudahale_tesisleri.geojson").to_crs(4326)
    g["lat"], g["lon"] = g.geometry.y, g.geometry.x
    return pd.DataFrame(g.drop(columns="geometry"))


@st.cache_data
def toplanma(tsu):
    g = gpd.read_file(PROC / "kadikoy_toplanma_alanlari.geojson").to_crs(4326)
    g["lat"], g["lon"] = g.geometry.y, g.geometry.x
    e = csv(f"kadikoy_toplanma_erisim{ek03(tsu)}.csv")
    kol = [c for c in e.columns if c.startswith(("itf_", "has_"))] + \
        ["sn", "dugum", "erisim_noktasi_sayisi"]
    d = pd.DataFrame(g.drop(columns="geometry")).merge(e[kol], on="sn", how="left")
    return d


@st.cache_data
def tsunami_alani(tsu):
    if not tsu:
        return None
    yol = PROC / "tsunami" / f"kadikoy_tsunami_alani_{tsu}.geojson"
    return gpd.read_file(yol).to_crs(4326).__geo_interface__ if yol.exists() else None


@st.cache_data(show_spinner="Yol ağı yükleniyor…")
def yol_kapanma(tsu):
    g = gpd.read_file(PROC / f"kadikoy_yol_kapanma{ek03(tsu)}.geojson").to_crs(4326)
    return g


@st.cache_resource(show_spinner="Yol düğümleri okunuyor…")
def dugum_koordinatlari():
    """graphml'den yalnizca dugum id / x / y okunur (osmnx gerektirmez)."""
    yol = RAW / "osm" / "kadikoy_yol_agi.graphml"
    ns = "{http://graphml.graphdrawing.org/xmlns}"
    anahtar = {}
    koord = {}
    for _, el in ET.iterparse(yol, events=("end",)):
        if el.tag == ns + "key" and el.get("for") == "node":
            anahtar[el.get("id")] = el.get("attr.name")
        elif el.tag == ns + "node":
            x = y = None
            for d in el.findall(ns + "data"):
                ad = anahtar.get(d.get("key"))
                if ad == "x":
                    x = float(d.text)
                elif ad == "y":
                    y = float(d.text)
            if x is not None:
                koord[int(el.get("id"))] = (x, y)
            el.clear()
        elif el.tag == ns + "edge":
            el.clear()
    return koord


def metre(lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    return np.c_[lon * 111320 * math.cos(math.radians(41.0)), lat * 110540]


class RotaAgi:
    """Kapanma geojson'undan yonsuz agirlikli graf (scipy csgraph)."""

    def __init__(self, yollar: gpd.GeoDataFrame, koord: dict):
        y = yollar.copy()
        y["a"], y["b"] = y[["u", "v"]].min(axis=1), y[["u", "v"]].max(axis=1)
        y = y.sort_values("sure_sn").drop_duplicates(["a", "b"]).reset_index(drop=True)
        dugumler = pd.Index(np.unique(np.r_[y["a"], y["b"]]))
        self.osm = dugumler
        self.ia = dugumler.get_indexer(y["a"])
        self.ib = dugumler.get_indexer(y["b"])
        self.sure = y["sure_sn"].to_numpy(float)
        self.p = y["p_kapanma"].clip(0, 0.999).to_numpy(float)
        self.uzunluk = y["length"].to_numpy(float)
        self.geom = y.geometry.to_numpy()
        self.ad = y["name"].fillna("").astype(str).to_numpy()
        self.n = len(dugumler)
        xy = np.array([koord.get(int(o), (np.nan, np.nan)) for o in dugumler])
        self.lonlat = xy
        gecerli = ~np.isnan(xy[:, 0])
        self._gecerli_idx = np.flatnonzero(gecerli)
        self._agac = cKDTree(metre(xy[gecerli, 0], xy[gecerli, 1]))
        self.kenar_no = {}
        for i, (a, b) in enumerate(zip(self.ia, self.ib)):
            self.kenar_no[(a, b)] = i
            self.kenar_no[(b, a)] = i

    def matris(self, agirlik, acik=None):
        a, b, w = self.ia, self.ib, agirlik
        if acik is not None:
            a, b, w = a[acik], b[acik], w[acik]
        w = np.maximum(w, 1e-6)
        return csr_matrix((np.r_[w, w], (np.r_[a, b], np.r_[b, a])),
                          shape=(self.n, self.n))

    def yakin_dugum(self, lon, lat):
        d, i = self._agac.query(metre([lon], [lat])[0])
        return int(self._gecerli_idx[i]), float(d)

    def yol(self, onceki, kaynak, hedef):
        if onceki[hedef] < 0 and hedef != kaynak:
            return None
        dizi = [hedef]
        while dizi[-1] != kaynak:
            dizi.append(onceki[dizi[-1]])
        return dizi[::-1]

    def kenarlar(self, dugum_yolu):
        return [self.kenar_no[(a, b)] for a, b in zip(dugum_yolu, dugum_yolu[1:])]


@st.cache_resource(show_spinner="Rota ağı kuruluyor…")
def rota_agi(tsu):
    return RotaAgi(yol_kapanma(tsu), dugum_koordinatlari())


# --------------------------------------------------------------------------
# Kenar cubugu
# --------------------------------------------------------------------------
st.sidebar.title("🚒 Kadıköy Deprem\nKarar Destek Paneli")
sen_ad = st.sidebar.selectbox("Deprem senaryosu", list(SENARYOLAR), index=0,
                              help="İBB'nin Mw 7.5 gece senaryosu temel alınır. "
                                   "Tsunami senaryoları İBB–ODTÜ 2020 Kadıköy "
                                   "tsunami raporundaki üç kaynaktır.")
TSU = SENARYOLAR[sen_ad]
BINA, KIRILGAN = True, "orta"
if TSU:
    BINA = st.sidebar.toggle("Tsunaminin binalara verdiği hasarı ekle", value=True,
                             help="Açıkken sular altında kalan binalarda ek "
                                  "kurtarma talebi oluşur.")
    if TSU == "LSY" and BINA:
        KIRILGAN = st.sidebar.select_slider(
            "Bina kırılganlığı varsayımı", ["dusuk", "orta", "yuksek"], value="orta",
            format_func={"dusuk": "Düşük", "orta": "Orta", "yuksek": "Yüksek"}.get)

poli = mahalle_poligonlari()
MAHALLELER = sorted(poli["mahalle"].tolist(), key=lambda s: s.replace("İ", "I"))
mah_sec = st.sidebar.selectbox("Mahalle", ["Tüm Kadıköy"] + MAHALLELER)
MAH = None if mah_sec == "Tüm Kadıköy" else mah_sec

st.sidebar.markdown("---")
st.sidebar.caption(
    "**Nasıl okunur?** Her sayı binlerce rastgele deprem sonrası durumun "
    "(hangi yolların enkazla kapandığı, kurtarmanın ne kadar sürdüğü) "
    "ortalamasıdır. Kesin tahmin değil, **olası durumların özeti**dir. "
    "Varsayımlar son sekmede listelenir.")

# Senaryoya bagli tablolar
mah_eris = csv(f"kadikoy_mahalle_erisim{ek03(TSU)}.csv")
dag_ozet = csv(f"kadikoy_dagitim_ozet{ek05(TSU, BINA, KIRILGAN)}.csv")
dag_mah = csv(f"kadikoy_dagitim_mahalle{ek05(TSU, BINA, KIRILGAN)}.csv")
tes = tesisler()
alanlar = toplanma(TSU)

st.title("Kadıköy — Deprem Sonrası Erişim ve Kurtarma Karar Destek Paneli")
st.caption(f"Senaryo: **{sen_ad}**"
           + (f" · tsunami bina hasarı: **{'açık' if BINA else 'kapalı'}**" if TSU else "")
           + f" · Seçili alan: **{mah_sec}**")

SEKMELER = ["🏠 Genel bakış", "🗺️ Harita", "🚒 Rota karşılaştırması",
               "📊 Erişilebilirlik", "🎲 Monte Carlo", "👷 Ekip dağıtımı",
               "📚 Varsayımlar ve doğrulama"]
BOLUM = st.radio("Bölüm", SEKMELER, horizontal=True, label_visibility="collapsed",
                 key="bolum")
st.divider()


OLCU_AD = {"risk_skoru": "Risk skoru", "itf_p90_dk": "İtfaiye p90 (dk)",
           "itf_ulasilamaz_olasilik": "İtfaiyenin ulaşamama olasılığı",
           "cok_agir_72s": "72 sa içinde ulaşılan çok ağır bina oranı",
           "cok_agir_medyan": "Medyan ilk ulaşma (saat)"}
olcu_ad = OLCU_AD
tablo = mah_eris.merge(dag_mah[["mahalle", "cok_agir_72s", "cok_agir_medyan"]],
                       on="mahalle", how="left")
tablo["secili"] = tablo["mahalle"] == MAH


def ozet_satiri(kap=VARSAYILAN_KAP, pol=VARSAYILAN_POL):
    s = dag_ozet[(dag_ozet["kapasite"] == kap) & (dag_ozet["politika"] == pol)]
    return s.iloc[0] if len(s) else None


# --------------------------------------------------------------------------
# 1) Genel bakis
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[0]:
    st.subheader("Bir bakışta durum")
    oz = ozet_satiri()
    if MAH:
        m = mah_eris[mah_eris["mahalle"] == MAH].iloc[0]
        pm = poli[poli["mahalle"] == MAH].iloc[0]
        dm = dag_mah[dag_mah["mahalle"] == MAH]
        dm = dm.iloc[0] if len(dm) else None
        c = st.columns(4)
        c[0].metric("Risk skoru (0–1)", f"{m['risk_skoru']:.2f}",
                    help=f"İstanbul'daki 959 mahalle içinde {int(m['risk_sirasi_istanbul'])}. sırada")
        c[1].metric("İtfaiye ulaşım süresi (kötü durum, p90)", f"{m['itf_p90_dk']:.1f} dk",
                    help="Senaryoların %90'ında itfaiye bu sürede veya daha kısa sürede ulaşır.")
        c[2].metric("İtfaiyenin hiç ulaşamama olasılığı",
                    yuzde(m["itf_ulasilamaz_olasilik"], 1))
        c[3].metric("Çok ağır hasarlı bina (İBB)", f"{int(pm['cok_agir_hasarli_bina_sayisi'])}")
        c = st.columns(4)
        if dm is not None:
            c[0].metric("72 saatte ulaşılan çok ağır hasarlı bina", yuzde(dm["cok_agir_72s"]),
                        help="İzinli personel çağrılır + en ağır hasarlı bina önce politikasında")
            c[1].metric("Medyan ilk ulaşma", f"{dm['cok_agir_medyan']:.0f} saat")
            c[2].metric("Sorumlu istasyon", str(dm["istasyon"]).replace(" İtfaiye İstasyonu", ""))
        c[3].metric("Hastane ulaşım süresi (p90)", f"{m['has_p90_dk']:.1f} dk")
        alan_m = alanlar[alanlar["mahalle"] == MAH]
        st.markdown(
            f"**Bu ne demek?** {MAH} mahallesinde deprem sonrası yolların bir kısmı enkazla "
            f"kapandığında itfaiye çoğu durumda **{m['itf_medyan_dk']:.1f} dk** içinde gelir; "
            f"kötü durumlarda bu **{m['itf_p90_dk']:.1f} dk**'ya çıkar. Mahalledeki "
            f"{len(alan_m)} toplanma alanının "
            f"{int((alan_m['itf_esik_ici_olasilik'] >= 0.9).sum())} tanesine itfaiye "
            f"en az %90 olasılıkla {ESIK_DK} dk içinde ulaşır."
            + (f" Asıl darboğaz yollar değil **ekip sayısıdır**: çok ağır hasarlı binaların "
               f"yarısına ilk ekibin ulaşması yaklaşık **{dm['cok_agir_medyan']:.0f} saat** sürer."
               if dm is not None else ""))
    else:
        c = st.columns(4)
        c[0].metric("Mahalle sayısı", len(mah_eris))
        c[1].metric("İtfaiye p90 (mahalle ortalaması)", f"{mah_eris['itf_p90_dk'].mean():.1f} dk",
                    help=f"En kötü mahalle: {mah_eris.loc[mah_eris['itf_p90_dk'].idxmax(), 'mahalle']}")
        dog = alanlar[alanlar["dogrulandi"] == True]  # noqa: E712
        c[2].metric(f"Toplanma alanlarına {ESIK_DK} dk içinde ulaşım (≥%90 olasılık)",
                    f"{int((dog['itf_esik_ici_olasilik'] >= 0.9).sum())} / {len(dog)}",
                    help="Yalnızca koordinatı doğrulanmış alanlar")
        c[3].metric("Çok ağır hasarlı bina (İBB)", int(poli["cok_agir_hasarli_bina_sayisi"].sum()))
        if oz is not None:
            c = st.columns(4)
            c[0].metric("72 saatte ulaşılan çok ağır hasarlı bina",
                        yuzde(oz["kadikoy_cok_agir_72s_oran_ort"]),
                        help="İzinli personel çağrılır + en ağır bina önce")
            c[1].metric("Kötü senaryoda (en kötü %5 sınırı)",
                        yuzde(oz["kadikoy_cok_agir_72s_oran_p05"]))
            c[2].metric("Medyan ilk ulaşma süresi", f"{oz['kadikoy_cok_agir_medyan_saat_ort']:.0f} saat")
            dis = ozet_satiri("dis_takviye")
            if dis is not None:
                c[3].metric("Dış takviye gelirse (72 sa)", yuzde(dis["kadikoy_cok_agir_72s_oran_ort"]))
        st.markdown(
            "**Ana mesaj:** Kadıköy'de yol kapanmaları itfaiyenin toplanma alanlarına "
            "ulaşmasını dakikalar düzeyinde geciktirir; ancak enkaz altındaki binalara "
            "ulaşmanın asıl sınırı **ekip sayısıdır**. Dış takviye ve en ağır hasarlı binaya "
            "öncelik vermek sonucu en çok değiştiren iki karardır.")

    st.markdown("#### Mahallelerin karşılaştırması")
    olcu = st.selectbox("Sıralama ölçüsü", list(olcu_ad), format_func=olcu_ad.get)
    grafik = alt.Chart(tablo).mark_bar().encode(
        x=alt.X(f"{olcu}:Q", title=olcu_ad[olcu]),
        y=alt.Y("mahalle:N", sort="-x", title=None),
        color=alt.condition("datum.secili", alt.value("#d62728"), alt.value("#4c78a8")),
        tooltip=["mahalle", alt.Tooltip(f"{olcu}:Q", format=".2f")],
    ).properties(height=480)
    st.altair_chart(grafik, width="stretch")


# --------------------------------------------------------------------------
# 2) Harita
# --------------------------------------------------------------------------
def renk_kapanma(p):
    if p >= 0.15:
        return "#b10026"
    if p >= 0.08:
        return "#e31a1c"
    if p >= 0.05:
        return "#fd8d3c"
    if p >= 0.03:
        return "#fecc5c"
    return "#9e9e9e"


def renk_ölçek(deger, vmin, vmax, ters=False):
    if pd.isna(deger):
        return "#cccccc"
    t = 0 if vmax == vmin else (deger - vmin) / (vmax - vmin)
    t = min(1, max(0, 1 - t if ters else t))
    palet = ["#ffffcc", "#fed976", "#feb24c", "#fd8d3c", "#f03b20", "#bd0026"]
    return palet[min(len(palet) - 1, int(t * len(palet)))]


def temel_harita(merkez=None, zoom=14):
    if merkez is None:
        b = (poli[poli["mahalle"] == MAH] if MAH else poli).total_bounds
        merkez = [(b[1] + b[3]) / 2, (b[0] + b[2]) / 2]
        zoom = 15 if MAH else 13
    m = folium.Map(location=merkez, zoom_start=zoom, tiles="OpenStreetMap",
                   control_scale=True)
    m.gorunum = dict(center=tuple(merkez), zoom=zoom)
    return m


def harita_goster(m, yukseklik, anahtar):
    st_folium(m, height=yukseklik, use_container_width=True, returned_objects=[],
              key=anahtar, **m.gorunum)


if BOLUM == SEKMELER[1]:
    st.subheader("Yol kapanma olasılığı ve müdahale tesisleri")
    c = st.columns([2, 2, 2])
    renk_olcu = c[0].selectbox("Mahalleleri renklendir", list(olcu_ad), format_func=olcu_ad.get,
                               key="harita_olcu")
    esik = c[1].slider("Gösterilecek en düşük yol kapanma olasılığı", 0.0, 0.20, 0.03, 0.01,
                       help="Haritayı sade tutmak için yalnız bu olasılığın üstündeki yollar çizilir.")
    katman = c[2].multiselect("Katmanlar", ["İtfaiye", "Hastane", "Toplanma alanı", "Tsunami alanı"],
                              default=["İtfaiye", "Hastane", "Toplanma alanı", "Tsunami alanı"])

    m = temel_harita()
    pg = poli.merge(tablo.drop(columns=["risk_skoru", "risk_sirasi_istanbul"]), on="mahalle",
                    how="left")
    ters = renk_olcu == "cok_agir_72s"
    vmin, vmax = pg[renk_olcu].min(), pg[renk_olcu].max()
    folium.GeoJson(
        pg[["mahalle", renk_olcu, "geometry"]].__geo_interface__,
        name="Mahalleler",
        style_function=lambda f: {
            "fillColor": renk_ölçek(f["properties"][renk_olcu], vmin, vmax, ters),
            "color": "#333" if f["properties"]["mahalle"] == MAH else "#777",
            "weight": 3 if f["properties"]["mahalle"] == MAH else 1,
            "fillOpacity": 0.35},
        tooltip=folium.GeoJsonTooltip(["mahalle", renk_olcu],
                                      aliases=["Mahalle", olcu_ad[renk_olcu]], localize=True),
    ).add_to(m)

    yollar = yol_kapanma(TSU)
    gos = yollar[yollar["p_kapanma"] >= esik][["name", "sinif", "p_kapanma", "p_enkaz",
                                                "p_tsunami", "acil_yol", "geometry"]].copy()
    gos["name"] = gos["name"].fillna("(adsız)")
    gos["p_yuzde"] = (100 * gos["p_kapanma"]).round(1)
    folium.GeoJson(
        gos.drop(columns=["p_kapanma", "p_enkaz", "p_tsunami"]).__geo_interface__,
        name="Yol kapanma olasılığı",
        style_function=lambda f: {"color": renk_kapanma(f["properties"]["p_yuzde"] / 100),
                                  "weight": 3 if f["properties"]["acil_yol"] else 2,
                                  "opacity": 0.85},
        tooltip=folium.GeoJsonTooltip(["name", "sinif", "p_yuzde", "acil_yol"],
                                      aliases=["Yol", "Sınıf", "Kapanma olasılığı %",
                                               "1. derece acil yol"]),
    ).add_to(m)

    if "Tsunami alanı" in katman and TSU:
        ta = tsunami_alani(TSU)
        if ta:
            folium.GeoJson(ta, name="Tsunami taşkın alanı",
                           style_function=lambda f: {"fillColor": "#2c7fb8", "color": "#2c7fb8",
                                                     "weight": 1, "fillOpacity": 0.45}).add_to(m)
    if "İtfaiye" in katman:
        for _, r in tes[tes["tur"] == "itfaiye"].iterrows():
            folium.Marker([r["lat"], r["lon"]], tooltip=f"🚒 {r['ad']} ({r['alt_tur']})",
                          icon=folium.Icon(color="red", icon="fire", prefix="fa")).add_to(m)
    if "Hastane" in katman:
        for _, r in tes[tes["tur"] == "hastane"].iterrows():
            folium.CircleMarker([r["lat"], r["lon"]], radius=5, color="#1f77b4", fill=True,
                                fill_opacity=0.9, tooltip=f"🏥 {r['ad']}").add_to(m)
    if "Toplanma alanı" in katman:
        for _, r in alanlar.iterrows():
            p90 = r["itf_p90_dk"]
            renk = "#888" if pd.isna(p90) else ("#1a9850" if p90 <= 7 else
                                                "#fdae61" if p90 <= ESIK_DK else "#d73027")
            folium.CircleMarker(
                [r["lat"], r["lon"]], radius=4, color=renk, fill=True, fill_opacity=0.9,
                tooltip=(f"🟢 {r['ad']} ({r['mahalle']})<br>İtfaiye p90: "
                         f"{'—' if pd.isna(p90) else f'{p90:.1f} dk'}"
                         + ("" if r["dogrulandi"] else "<br>⚠️ konum doğrulanmadı"))).add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    harita_goster(m, 620, f"harita_{TSU}_{MAH}")
    st.caption("Yol rengi: gri < %3 · sarı %3–5 · turuncu %5–8 · kırmızı %8–15 · koyu kırmızı ≥ %15 "
               "(kalın çizgi = İBB 1. derece acil ulaşım yolu). Toplanma alanı rengi: itfaiyenin "
               "kötü durumda (p90) ulaşma süresi — yeşil ≤ 7 dk, turuncu 7–10 dk, kırmızı > 10 dk.")
    st.info(f"Seçili eşiğin üzerinde **{len(gos):,}** yol parçası var (toplam {len(yollar):,}). "
            f"Bir senaryoda ortalama kapanan yol payı: **%{100 * yollar['p_kapanma'].mean():.1f}**.")


# --------------------------------------------------------------------------
# 3) Rota karsilastirmasi
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[2]:
    st.subheader("En kısa rota mı, en güvenilir rota mı?")
    st.markdown(
        "**En kısa rota** normal koşullarda en hızlı yoldur. **En güvenilir rota** dar ve "
        "enkaz riski yüksek sokaklardan kaçınır: biraz daha uzun sürebilir ama açık kalma "
        "olasılığı daha yüksektir. Ağırlık kaydırıcısı, bir yol parçasının kapanma riskine "
        "kaç saniyelik ceza verildiğini belirler.")
    ag = rota_agi(TSU)
    itf = tes[tes["tur"] == "itfaiye"].copy()
    itf_dugum = {}
    for _, r in itf.iterrows():
        i, d = ag.yakin_dugum(r["lon"], r["lat"])
        if d <= 300:
            itf_dugum[r["ad"]] = i

    hedefler = alanlar if MAH is None else alanlar[alanlar["mahalle"] == MAH]
    hedefler = hedefler.sort_values(["mahalle", "ad"])
    c = st.columns([3, 3, 2])
    hedef_ad = c[0].selectbox(
        "Hedef toplanma alanı", hedefler.index,
        format_func=lambda i: f"{hedefler.at[i, 'ad']} — {hedefler.at[i, 'mahalle']}"
                              + ("" if hedefler.at[i, "dogrulandi"] else " ⚠️"))
    hr = hedefler.loc[hedef_ad]
    h_i, h_d = ag.yakin_dugum(hr["lon"], hr["lat"])

    # Her istasyonun en kisa suresi -> varsayilan en yakin istasyon
    taban = dijkstra(ag.matris(ag.sure), directed=False, indices=list(itf_dugum.values()))
    ist_sure = {ad: taban[k, h_i] / 60 for k, ad in enumerate(itf_dugum)}
    ist_sira = sorted(ist_sure, key=ist_sure.get)
    ist_ad = c[1].selectbox("Çıkış istasyonu", ist_sira,
                            format_func=lambda a: f"{a.replace(' İtfaiye İstasyonu', '')} "
                                                  f"({ist_sure[a]:.1f} dk)")
    lam = c[2].slider("Risk ağırlığı (sn)", 0, 1200, 120, 30,
                      help="Maliyet = süre + ağırlık × (−ln(1−p)). 120 sn modelin varsayılanı.")
    kaynak = itf_dugum[ist_ad]

    _, on1 = dijkstra(ag.matris(ag.sure), directed=False, indices=kaynak,
                      return_predecessors=True)
    maliyet = ag.sure + lam * -np.log1p(-ag.p)
    _, on2 = dijkstra(ag.matris(maliyet), directed=False, indices=kaynak,
                      return_predecessors=True)
    y1, y2 = ag.yol(on1, kaynak, h_i), ag.yol(on2, kaynak, h_i)

    if y1 is None:
        st.error("Bu alan seçilen istasyondan yol ağı üzerinden erişilemiyor.")
    else:
        k1, k2 = ag.kenarlar(y1), ag.kenarlar(y2)

        def rota_bilgi(k):
            return dict(sure=ag.sure[k].sum() / 60, acik=float(np.prod(1 - ag.p[k])),
                        km=ag.uzunluk[k].sum() / 1000, parca=len(k),
                        riskli=int((ag.p[k] >= 0.08).sum()))

        b1, b2 = rota_bilgi(k1), rota_bilgi(k2)

        n_mc = st.select_slider("Hızlı Monte Carlo senaryo sayısı", [200, 500, 1000, 2000], 500)
        tohum = 42

        @st.cache_data(show_spinner="Senaryolar simüle ediliyor…")
        def hizli_mc(tsu, kaynak, hedef, k1, k2, n, tohum):
            ag_ = rota_agi(tsu)
            rng = np.random.default_rng(tohum)
            a1 = np.empty(n, bool)
            a2 = np.empty(n, bool)
            en_iyi = np.empty(n)
            for s in range(n):
                acik = rng.random(len(ag_.p)) >= ag_.p
                a1[s], a2[s] = acik[list(k1)].all(), acik[list(k2)].all()
                d = dijkstra(ag_.matris(ag_.sure, acik), directed=False, indices=kaynak)
                en_iyi[s] = d[hedef] / 60
            return a1, a2, en_iyi

        a1, a2, en_iyi = hizli_mc(TSU, kaynak, h_i, tuple(k1), tuple(k2), n_mc, tohum)
        ulasilabilir = np.isfinite(en_iyi)

        tab = pd.DataFrame({
            "": ["Normal koşulda süre", "Uzunluk", "Yol parçası sayısı",
                 "Riskli parça (p ≥ %8)", "Rotanın tamamen açık kalma olasılığı (hesap)",
                 f"Rotanın açık kalma oranı (MC, {n_mc} senaryo)"],
            "⚡ En kısa rota": [f"{b1['sure']:.1f} dk", f"{b1['km']:.2f} km", str(b1["parca"]),
                               str(b1["riskli"]), yuzde(b1["acik"], 1), yuzde(a1.mean(), 1)],
            "🛡️ En güvenilir rota": [f"{b2['sure']:.1f} dk", f"{b2['km']:.2f} km", str(b2["parca"]),
                                    str(b2["riskli"]), yuzde(b2["acik"], 1), yuzde(a2.mean(), 1)],
        })
        cc = st.columns([3, 2])
        with cc[0]:
            st.dataframe(tab, hide_index=True, width="stretch")
            if y1 == y2:
                st.info("Bu ağırlıkta iki rota aynı. Kaydırıcıyı artırarak riskten daha çok "
                        "kaçınan rotayı görebilirsiniz.")
            else:
                fark = b2["sure"] - b1["sure"]
                st.success(f"Güvenilir rota **{fark:+.1f} dk** daha uzun, ama tamamen açık kalma "
                           f"olasılığı **{yuzde(b1['acik'])} → {yuzde(b2['acik'])}**.")
        with cc[1]:
            st.metric("Alana herhangi bir yoldan ulaşılabilme olasılığı", yuzde(ulasilabilir.mean(), 1))
            if ulasilabilir.any():
                st.metric("Kapanmalar bilinseydi en iyi süre (medyan / p90)",
                          f"{np.median(en_iyi[ulasilabilir]):.1f} / "
                          f"{np.percentile(en_iyi[ulasilabilir], 90):.1f} dk")
            if h_d > 150:
                st.warning(f"Alan en yakın yol düğümüne {h_d:.0f} m uzaklıkta; son kısım yürüyerek.")

        ir = itf[itf["ad"] == ist_ad].iloc[0]
        mesafe_km = math.dist(metre([ir["lon"]], [ir["lat"]])[0],
                              metre([hr["lon"]], [hr["lat"]])[0]) / 1000
        hm = temel_harita(merkez=[(ir["lat"] + hr["lat"]) / 2, (ir["lon"] + hr["lon"]) / 2],
                          zoom=16 if mesafe_km < 0.8 else 15 if mesafe_km < 1.8 else
                          14 if mesafe_km < 3.5 else 13)

        def ciz(k, renk, ad, kalin):
            parcalar = [[(y, x) for x, y in g.coords] for g in ag.geom[k]]
            folium.PolyLine(parcalar, color=renk, weight=kalin, opacity=0.85, tooltip=ad).add_to(hm)

        ciz(k1, "#ff7f0e", "⚡ En kısa rota", 7)
        ciz(k2, "#2ca02c", "🛡️ En güvenilir rota", 4)
        riskli = [i for i in set(k1) | set(k2) if ag.p[i] >= 0.05]
        for i in riskli:
            folium.PolyLine([(y, x) for x, y in ag.geom[i].coords], color="#b10026", weight=9,
                            opacity=0.35,
                            tooltip=f"{ag.ad[i] or '(adsız)'} — kapanma %{100 * ag.p[i]:.1f}").add_to(hm)
        folium.Marker([ir["lat"], ir["lon"]], tooltip=ist_ad,
                      icon=folium.Icon(color="red", icon="fire", prefix="fa")).add_to(hm)
        folium.Marker([hr["lat"], hr["lon"]], tooltip=hr["ad"],
                      icon=folium.Icon(color="green", icon="flag", prefix="fa")).add_to(hm)
        harita_goster(hm, 520, f"rota_{TSU}_{hedef_ad}_{ist_ad}_{lam}")
        st.caption("Turuncu = en kısa rota · yeşil = en güvenilir rota · kırmızı gölge = kapanma "
                   "olasılığı %5'in üstündeki parçalar. MC: her senaryoda her yol parçası kendi "
                   "olasılığıyla kapanır; 'kapanmalar bilinseydi' süresi ekibin açık yolları "
                   "önceden bildiği iyimser durumdur. Rotanın *tamamen* açık kalma olasılığının "
                   "düşük görünmesi normaldir: tek bir parça kapansa bile ekip alternatif yoldan "
                   "devam eder; asıl ölçü sağdaki 'ulaşılabilme olasılığı' ve süredir.")


# --------------------------------------------------------------------------
# 4) Erisilebilirlik
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[3]:
    st.subheader("Erişilebilirlik oranları")
    st.markdown(f"Her mahalle ve toplanma alanı için itfaiye ve hastanenin **{ESIK_DK} dk içinde** "
                "ulaşma olasılığı ve süre dağılımı (yol kapanmaları dahil).")
    yuz = st.column_config.ProgressColumn
    kol = {
        "mahalle": "Mahalle",
        "risk_skoru": st.column_config.NumberColumn("Risk", format="%.2f"),
        "itf_medyan_dk": st.column_config.NumberColumn("İtfaiye medyan (dk)", format="%.1f"),
        "itf_p90_dk": st.column_config.NumberColumn("İtfaiye p90 (dk)", format="%.1f"),
        "itf_esik_ici_olasilik": yuz(f"İtfaiye ≤{ESIK_DK} dk", min_value=0, max_value=1, format="percent"),
        "itf_ulasilamaz_olasilik": st.column_config.NumberColumn("İtfaiye ulaşamaz", format="percent"),
        "has_medyan_dk": st.column_config.NumberColumn("Hastane medyan (dk)", format="%.1f"),
        "has_p90_dk": st.column_config.NumberColumn("Hastane p90 (dk)", format="%.1f"),
        "has_esik_ici_olasilik": yuz(f"Hastane ≤{ESIK_DK} dk", min_value=0, max_value=1, format="percent"),
    }
    gt = mah_eris if MAH is None else mah_eris[mah_eris["mahalle"] == MAH]
    st.markdown("##### Mahalleler")
    st.dataframe(gt[list(kol)].sort_values("itf_p90_dk", ascending=False), column_config=kol,
                 hide_index=True, width="stretch")

    st.markdown("##### Toplanma alanları")
    sadece_dog = st.checkbox("Yalnız konumu doğrulanmış alanlar", value=True)
    ta = alanlar if MAH is None else alanlar[alanlar["mahalle"] == MAH]
    if sadece_dog:
        ta = ta[ta["dogrulandi"] == True]  # noqa: E712
    kol2 = {"ad": "Toplanma alanı", **{k: v for k, v in kol.items() if k != "risk_skoru"},
            "erisim_noktasi_sayisi": st.column_config.NumberColumn("Giriş noktası")}
    st.dataframe(ta[list(kol2)].sort_values("itf_p90_dk", ascending=False), column_config=kol2,
                 hide_index=True, width="stretch", height=380)
    c = st.columns(2)
    c[0].download_button("Mahalle tablosunu indir (CSV)", gt.to_csv(index=False).encode("utf-8-sig"),
                         f"mahalle_erisim{ek03(TSU)}.csv", "text/csv")
    c[1].download_button("Toplanma alanı tablosunu indir (CSV)",
                         ta.to_csv(index=False).encode("utf-8-sig"),
                         f"toplanma_erisim{ek03(TSU)}.csv", "text/csv")
    with st.expander("Bu sayılar nasıl hesaplandı?"):
        st.markdown(
            "- Her senaryoda her yol parçası, çevresindeki binaların yıkılma olasılığına, yol "
            "sınıfına, köprü/tünel olup olmamasına (ve tsunamide su derinliğine) göre kapanır.\n"
            "- İtfaiye en yakın açık yoldan gider; alanın 100 m yakınındaki herhangi bir yol "
            "noktasına ulaşması yeterlidir (son metreler yürüyerek).\n"
            "- **p90**: senaryoların %90'ında ulaşım bu süreden kısadır (kötü gün göstergesi).\n"
            "- **Ulaşamaz**: alanın hiçbir yoldan erişilemediği senaryoların payı.")


# --------------------------------------------------------------------------
# 5) Monte Carlo
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[4]:
    st.subheader("Monte Carlo sonuçları: sonuçlar ne kadar güvenilir?")
    st.markdown(
        "Model, aynı depremi binlerce kez farklı rastgele kapanmalar ve kurtarma süreleriyle "
        "tekrar oynatır. Tekrar sayısı arttıkça sonuçlar sabitlenir. Aşağıdaki grafikler 300'den "
        "5.000 tekrara kadar sonucun ve **%95 güven aralığının** nasıl değiştiğini gösterir. "
        "(Bu analiz temel deprem senaryosu için yapılmıştır.)")
    y3, y5, t5 = csv("monte_carlo/03_yakinsama.csv"), csv("monte_carlo/05_yakinsama.csv"), \
        csv("monte_carlo/05_tekrarlar.csv")
    if y3 is None:
        st.warning("Monte Carlo çıktıları bulunamadı: `python src/09_monte_carlo_yakinsama.py`")
    else:
        c = st.columns(2)
        hedef = c[0].radio("Ulaşım hedefi", ["itfaiye", "hastane"], horizontal=True,
                           format_func=str.capitalize)
        olc = c[1].radio("Ölçü", ["ort_sure_dk", "cvar95_dk", "ulasilamaz_p"], horizontal=True,
                         format_func={"ort_sure_dk": "Ortalama süre",
                                      "cvar95_dk": "En kötü %5 ortalaması",
                                      "ulasilamaz_p": "Ulaşılamama olasılığı"}.get)
        ga = {"ort_sure_dk": "ort_sure", "cvar95_dk": "cvar95", "ulasilamaz_p": "ulasilamaz"}[olc]
        d = y3[y3["hedef"] == hedef]
        taban_g = alt.Chart(d).encode(x=alt.X("N:O", title="Tekrar sayısı (N)", axis=alt.Axis(labelAngle=0)))
        g = taban_g.mark_errorbar(ticks=True, color="#4c78a8").encode(
            y=alt.Y(f"{ga}_ga_alt:Q", title="%95 güven aralığı", scale=alt.Scale(zero=False)),
            y2=f"{ga}_ga_ust:Q") + taban_g.mark_point(filled=True, size=80, color="#d62728").encode(
            y=f"{olc}:Q", tooltip=["N", alt.Tooltip(f"{olc}:Q", format=".4f"),
                                   alt.Tooltip(f"{ga}_ga_alt:Q", format=".4f"),
                                   alt.Tooltip(f"{ga}_ga_ust:Q", format=".4f")])
        st.altair_chart(g.properties(height=320), width="stretch")
        son = d.iloc[-1]
        st.markdown(f"5.000 tekrarda {hedef} için ortalama ulaşım **{son['ort_sure_dk']:.2f} dk** "
                    f"[{son['ort_sure_ga_alt']:.2f}–{son['ort_sure_ga_ust']:.2f}], en kötü %5 "
                    f"senaryonun ortalaması **{son['cvar95_dk']:.2f} dk**, ulaşılamama olasılığı "
                    f"**%{100 * son['ulasilamaz_p']:.2f}**.")

        st.markdown("##### Kurtarma simülasyonu: 72 saatte ulaşılan çok ağır hasarlı bina oranı")
        c = st.columns([3, 2])
        with c[0]:
            if t5 is not None:
                t5 = t5.copy()
                sinir = t5["cok_agir_72s"].quantile(0.05)
                t5["bolge"] = np.where(t5["cok_agir_72s"] <= sinir, "En kötü %5", "Diğer")
                h = alt.Chart(t5).mark_bar().encode(
                    x=alt.X("cok_agir_72s:Q", bin=alt.Bin(maxbins=40), title="72 saatte ulaşılan oran",
                            axis=alt.Axis(format="%")),
                    y=alt.Y("count():Q", title="Tekrar sayısı"),
                    color=alt.Color("bolge:N", scale=alt.Scale(domain=["Diğer", "En kötü %5"],
                                                               range=["#4c78a8", "#d62728"]),
                                    legend=alt.Legend(title=None, orient="top")))
                st.altair_chart(h.properties(height=300), width="stretch")
        with c[1]:
            if y5 is not None:
                s5 = y5.iloc[-1]
                st.metric(f"Ortalama (N={int(s5['N'])})", yuzde(s5["cok_agir_72s_ort"], 1),
                          help=f"%95 GA: {yuzde(s5['cok_agir_72s_ga_alt'], 1)} – "
                               f"{yuzde(s5['cok_agir_72s_ga_ust'], 1)}")
                st.metric("En kötü %5 senaryonun ortalaması", yuzde(s5["en_kotu5_ort"], 1))
                st.metric("Medyan ilk ulaşma süresi", f"{s5['ilk_ulasma_medyan_saat']:.1f} saat")
                st.caption("İzinli personel çağrılır + en ağır hasarlı bina önce politikası.")
        with st.expander("Yakınsama tablosu (tüm N değerleri)"):
            st.dataframe(y5, hide_index=True, width="stretch")
            st.dataframe(y3, hide_index=True, width="stretch")
        if (ORNEK / "monte_carlo_yakinsama.png").exists():
            with st.expander("Ayrıntılı yakınsama grafiği"):
                st.image(str(ORNEK / "monte_carlo_yakinsama.png"))


# --------------------------------------------------------------------------
# 6) Ekip dagitimi
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[5]:
    st.subheader("Ekip dağıtım senaryoları")
    st.markdown(
        "Olay tabanlı simülasyon: her çok ağır / ağır hasarlı binada kurtarma ihtiyacı doğar; "
        "itfaiye ekipleri kapalı yolları keşfederek binalara gider. Dört kapasite durumu ve iki "
        "öncelik kuralı karşılaştırılır. Çubuklar ortalama, çizgiler %5–%95 aralığıdır.")
    metrik = st.radio("Ölçü", ["cok_agir_72s_oran", "cok_agir_24s_oran", "72s_oran"], horizontal=True,
                      format_func={"cok_agir_72s_oran": "Çok ağır binalar — 72 saat",
                                   "cok_agir_24s_oran": "Çok ağır binalar — 24 saat",
                                   "72s_oran": "Tüm kurtarma talebi — 72 saat"}.get)
    d = dag_ozet.copy()
    d["Kapasite"] = d["kapasite"].map(KAPASITE_AD)
    d["Politika"] = d["politika"].map(POLITIKA_AD)
    b = f"kadikoy_{metrik}"
    kisa_pol = {"en_agir_once": "en ağır önce", "en_yakin": "en yakın önce"}
    d["Senaryo"] = d["Kapasite"] + " · " + d["politika"].map(kisa_pol)
    sira = [f"{KAPASITE_AD[k]} · {kisa_pol[p]}" for k in KAPASITE_AD for p in kisa_pol]
    taban_g = alt.Chart(d).encode(y=alt.Y("Senaryo:N", sort=sira, title=None,
))
    g = taban_g.mark_bar().encode(
        x=alt.X(f"{b}_ort:Q", title="Ulaşılan bina oranı", axis=alt.Axis(format="%"),
                scale=alt.Scale(domain=[0, 1])),
        color=alt.Color("Politika:N", legend=alt.Legend(orient="top", title=None)),
        tooltip=["Kapasite", "Politika", alt.Tooltip(f"{b}_ort:Q", format=".1%", title="Ortalama"),
                 alt.Tooltip(f"{b}_p05:Q", format=".1%", title="%5"),
                 alt.Tooltip(f"{b}_p95:Q", format=".1%", title="%95")]) + \
        taban_g.mark_rule(color="black").encode(x=f"{b}_p05:Q", x2=f"{b}_p95:Q")
    st.altair_chart(g.properties(height=340, padding={"left": 60, "top": 5, "right": 5, "bottom": 5})
                    .configure_axisY(labelLimit=400), width="stretch")
    nb, iz = ozet_satiri("nobetci", "en_agir_once"), ozet_satiri()
    di = ozet_satiri("dis_takviye", "en_agir_once")
    if nb is not None and iz is not None and di is not None:
        st.markdown(
            f"**Karar için okuma:** Yalnız nöbetçi vardiya ile çok ağır hasarlı binaların "
            f"{yuzde(nb['kadikoy_cok_agir_72s_oran_ort'])}'ına 72 saatte ulaşılabilir. İzinli "
            f"personel çağrıldığında bu {yuzde(iz['kadikoy_cok_agir_72s_oran_ort'])}, dış takviyeyle "
            f"{yuzde(di['kadikoy_cok_agir_72s_oran_ort'])} olur. 'En ağır bina önce' kuralı her "
            f"kapasite düzeyinde 'en yakın bina önce'den belirgin şekilde iyidir.")

    st.markdown("##### Mahalle bazında ilk ulaşma süresi (medyan, saat)")
    dm = dag_mah.rename(columns={"medyan_saat_izinli_cagrisi": KAPASITE_AD["izinli_cagrisi"],
                                 "medyan_saat_dis_takviye": KAPASITE_AD["dis_takviye"],
                                 "medyan_saat_deniz_takviye": KAPASITE_AD["deniz_takviye"]})
    if MAH:
        dm = dm[dm["mahalle"] == MAH]
    st.dataframe(
        dm.drop(columns=["risk_skoru"]).sort_values("cok_agir_medyan", ascending=False),
        hide_index=True, width="stretch",
        column_config={"cok_agir_72s": st.column_config.ProgressColumn(
                           "72 sa içinde ulaşılan çok ağır bina", min_value=0, max_value=1,
                           format="percent"),
                       "cok_agir_medyan": st.column_config.NumberColumn("Medyan ilk ulaşma (sa)",
                                                                        format="%.0f"),
                       "cok_agir_hasarli_bina_sayisi": "Çok ağır bina",
                       **{KAPASITE_AD[k]: st.column_config.NumberColumn(KAPASITE_AD[k] + " (sa)", format="%.0f")
                          for k in ("izinli_cagrisi", "dis_takviye", "deniz_takviye")},
                       "istasyon": "Sorumlu istasyon", "mahalle": "Mahalle"})

    st.markdown("---")
    st.markdown("#### 🧮 \"Ya olursa?\" hesaplayıcısı (istasyon kapasitesi)")
    st.caption("Basit kapasite formülü: bitirme süresi = kurtarma gereken bina × bina başı süre ÷ "
               "ekip sayısı × (24 ÷ günlük çalışma saati). Yolları ve sırayı hesaba katmaz; "
               "hangi istasyonun darboğaz olduğunu hızlıca görmek içindir.")
    ik = csv("kadikoy_istasyon_kapasite.csv")
    c = st.columns(5)
    ekip_c = c[0].slider("Ekip sayısı çarpanı", 0.5, 4.0, 1.0, 0.25,
                         help="2 = izinli vardiya da katıldı")
    kurt = c[1].slider("Bina başı kurtarma (saat)", 2.0, 15.0, 6.0, 0.5)
    calis = c[2].slider("Günlük çalışma (saat)", 8, 24, 18, 1)
    pay_ca = c[3].slider("Çok ağır binalarda kurtarma payı", 0.5, 1.0, 0.9, 0.05)
    pay_a = c[4].slider("Ağır binalarda kurtarma payı", 0.0, 0.6, 0.25, 0.05)
    hs = ik.copy()
    hs["Ekip"] = hs["ekip"] * ekip_c
    hs["Talep (bina)"] = pay_ca * hs["cok_agir"] + pay_a * hs["agir"]
    hs["Bitirme (saat)"] = hs["Talep (bina)"] * kurt / hs["Ekip"] * 24 / calis
    hs["72 sa içinde biten pay"] = (72 / hs["Bitirme (saat)"]).clip(upper=1)
    hs["İstasyon"] = hs["ad"].str.replace(" İtfaiye İstasyonu", "")
    gh = alt.Chart(hs).mark_bar().encode(
        x=alt.X("Bitirme (saat):Q", title="Bitirme (saat)"), y=alt.Y("İstasyon:N", sort="-x", title=None),
        color=alt.condition("datum['Bitirme (saat)'] > 72", alt.value("#d62728"), alt.value("#2ca02c")),
        tooltip=["İstasyon", alt.Tooltip("Ekip:Q", format=".1f"),
                 alt.Tooltip("Talep (bina):Q", format=".0f"),
                 alt.Tooltip("Bitirme (saat):Q", format=".0f")])
    kural = alt.Chart(pd.DataFrame({"x": [72]})).mark_rule(strokeDash=[4, 4]).encode(x=alt.X("x:Q", title="Bitirme (saat)"))
    st.altair_chart((gh + kural).properties(height=260), width="stretch")
    toplam = (hs["Talep (bina)"] * kurt).sum() / (hs["Ekip"].sum()) * 24 / calis
    st.markdown(f"Tüm istasyonlar birlikte çalışsa bile tüm talebin bitmesi yaklaşık "
                f"**{toplam:.0f} saat** sürer (kırmızı çubuk = 72 saatin üstü).")
    st.dataframe(hs[["İstasyon", "İlçe", "Statü", "Ekip", "Talep (bina)", "Bitirme (saat)",
                     "72 sa içinde biten pay"]], hide_index=True, width="stretch",
                 column_config={"Ekip": st.column_config.NumberColumn(format="%.1f"),
                                "Talep (bina)": st.column_config.NumberColumn(format="%.0f"),
                                "Bitirme (saat)": st.column_config.NumberColumn(format="%.0f"),
                                "72 sa içinde biten pay": st.column_config.ProgressColumn(
                                    min_value=0, max_value=1, format="percent")})


# --------------------------------------------------------------------------
# 7) Varsayimlar ve dogrulama
# --------------------------------------------------------------------------
if BOLUM == SEKMELER[6]:
    st.subheader("Model varsayımları, duyarlılık ve doğrulama")
    par = pd.read_csv(PROJE / "data" / "parametreler.csv")
    tur_ad = {"veri": "Veri", "literatur": "Literatür", "literatur_yontem": "Literatür (yöntem)",
              "varsayim": "Varsayım", "dogrulama_testi": "Doğrulama testi"}
    secim = st.multiselect("Kaynak türü", list(tur_ad), default=list(tur_ad), format_func=tur_ad.get)
    p = par[par["kaynak_turu"].isin(secim)].copy()
    p["kaynak_turu"] = p["kaynak_turu"].map(tur_ad)
    st.dataframe(p[["parametre", "aciklama", "birim", "dusuk", "orta", "yuksek", "kaynak_turu",
                    "kaynak", "gerekce"]], hide_index=True, width="stretch", height=360,
                 column_config={"parametre": "Parametre", "aciklama": "Açıklama", "birim": "Birim",
                                "dusuk": "Düşük", "orta": "Orta", "yuksek": "Yüksek",
                                "kaynak_turu": "Kaynak türü", "kaynak": "Kaynak",
                                "gerekce": "Gerekçe / not"})
    st.caption(f"{(par['kaynak_turu'] == 'varsayim').sum()} parametre açıkça **varsayım** olarak "
               "işaretlidir; bunların etkisi aşağıdaki duyarlılık analiziyle ölçülmüştür.")
    c = st.columns(2)
    if (ORNEK / "duyarlilik_tornado.png").exists():
        c[0].markdown("##### Duyarlılık (hangi varsayım sonucu en çok değiştiriyor?)")
        c[0].image(str(ORNEK / "duyarlilik_tornado.png"))
    if (ORNEK / "model_dogrulama.png").exists():
        c[1].markdown("##### Model doğrulaması")
        c[1].image(str(ORNEK / "model_dogrulama.png"))
    b_sen = csv("dogrulama/B_senaryolar.csv")
    if b_sen is not None:
        st.markdown("##### Senaryo karşılaştırması (doğrulama B)")
        st.dataframe(b_sen[["senaryo", "izinli_72s", "izinli_72s_kotu5", "izinli_medyan_saat",
                            "dis_72s", "alan_p90_ort_dk", "alan_p90_en_kotu_dk", "ulasilamaz_ort"]],
                     hide_index=True, width="stretch",
                     column_config={"senaryo": "Senaryo",
                                    "izinli_72s": st.column_config.NumberColumn("72 sa (izinli)", format="percent"),
                                    "izinli_72s_kotu5": st.column_config.NumberColumn("En kötü %5", format="percent"),
                                    "izinli_medyan_saat": st.column_config.NumberColumn("Medyan (sa)", format="%.1f"),
                                    "dis_72s": st.column_config.NumberColumn("72 sa (dış takviye)", format="percent"),
                                    "alan_p90_ort_dk": st.column_config.NumberColumn("Alan p90 ort. (dk)", format="%.2f"),
                                    "alan_p90_en_kotu_dk": st.column_config.NumberColumn("Alan p90 en kötü (dk)", format="%.1f"),
                                    "ulasilamaz_ort": st.column_config.NumberColumn("Ulaşılamaz", format="percent")})
    c3 = csv("dogrulama/C3_zamanlama.csv")
    if c3 is not None:
        with st.expander("Gerçek depremlerle karşılaştırma (Haiti, Marmara, Kahramanmaraş…)"):
            st.dataframe(c3, hide_index=True, width="stretch")
            st.caption("Kadıköy için gerçek deprem sonrası veri yoktur; karşılaştırma büyüklük "
                       "sırası ve yön tutarlılığı içindir (örüntü tabanlı doğrulama).")
    st.warning("**Sınırlılıklar:** Sivil (gönüllü) kurtarma, deprem sonrası yangınlar, trafik "
               "sıkışıklığı ve gerçek zamanlı bilgi paylaşımı modellenmedi. İlk 24 saat bu nedenle "
               "kötümserdir. Sonuçlar karar desteği içindir; saha planlamasının yerini tutmaz.")
