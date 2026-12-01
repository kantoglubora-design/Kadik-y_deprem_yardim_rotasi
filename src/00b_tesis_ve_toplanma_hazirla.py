# -*- coding: utf-8 -*-
"""
00b - TESIS VE TOPLANMA ALANI VERISINI HAZIRLA (Kadikoy)

00_veri_indir.py'nin indirdigi OSM verisini, IBB acik verisi ve Kadikoy
Kaymakamligi'nin resmi toplanma alani listesiyle tamamlar.

Kaynaklar (hepsi data/raw/ altina indirilir):
  - IBB Itfaiye Istasyon Konumlari (2025)
  - IBB Saglik Kurum ve Kuruluslari
  - IBB 1. Derece Acil Ulasim Yollari (UKOME 2024/2-1)
  - IBB Kentsel Acik ve Yesil Alanlar (park poligonlari)
  - Kadikoy Kaymakamligi - Afet ve Acil Durum Toplanma Alanlari (PDF, 18.10.2021)
  - OSM: Kadikoy'deki isimli park/okul/cami/otopark/pazar alanlari (Overpass)

Toplanma alanlari listesinde KOORDINAT YOK, yalnizca mahalle + isim var.
Konumlarini iki adimda buluyoruz:
  1. Ayni mahalledeki IBB yesil alanlari + OSM isimli nesnelerle isim eslestirme
  2. Bulunamayanlar icin OSM Nominatim'de arama
Her iki adimda da (a) bulunan konum PDF'te yazan mahallenin icinde olmali,
(b) bulunan nesnenin ismi PDF'teki isimle yeterince benzesmeli. Iki sarti
saglamayan aday reddedilir. Bulunamayanlar elle tamamlanmak uzere CSV'ye yazilir.

Ciktilar (data/processed/):
  kadikoy_toplanma_alanlari.geojson       -> konumu bulunan alanlar
  kadikoy_toplanma_alanlari_eksik.csv     -> elle tamamlanmasi gerekenler
  kadikoy_mudahale_tesisleri.geojson      -> itfaiye, hastane, 112, polis
  kadikoy_acil_ulasim_yollari.geojson     -> 1. derece acil ulasim yollari

Kullanim:
    python src/00b_tesis_ve_toplanma_hazirla.py
"""

import difflib
import json
import re
import sys
import time
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from shapely.geometry import Point

PROJE = Path(__file__).resolve().parent.parent
RAW = PROJE / "data" / "raw"
IBB = RAW / "ibb"
OSM = RAW / "osm"
OUT = PROJE / "data" / "processed"

ILCE = "Kadıköy"
UTM = 32635  # metre cinsinden islemler icin

IBB_KAYNAKLAR = {
    "itfaiye_istasyonlari_2025.xlsx":
        "https://data.ibb.gov.tr/dataset/75cd7b09-dafb-41fa-90c9-9c7396a58700/resource/"
        "d3efb4ce-90b4-46b6-a96e-bbbe5b1e0234/download/itfaiye-istasyon-konumlar.2025.xlsx",
    "saglik_tesisleri.xlsx":
        "https://data.ibb.gov.tr/dataset/bd3b9489-c7d5-4ff3-897c-8667f57c70bb/resource/"
        "f2154883-68e3-41dc-b2be-a6c2eb721c9e/download/saglik-tesisleri.xlsx",
    "acil_ulasim_yollari.geojson":
        "https://data.ibb.gov.tr/dataset/5122aba9-da03-4be7-8951-defb7329d113/resource/"
        "04a631ea-e5b7-4843-af98-203c1dbc6bb7/download/acil_ulasim_yollari_verisi.geojson",
    "kentsel_acik_yesil_alanlar.geojson":
        "https://data.ibb.gov.tr/dataset/82e809cf-9465-407a-91cd-ac745d6fbc95/resource/"
        "41ddb7a6-6931-4176-9614-2c2892da5307/download/yaysis_mahal_geo_data.geojson",
    "mahalle_bina_sayilari_2017.csv":
        "https://data.ibb.gov.tr/dataset/be3582eb-09d7-42f8-84d3-b3817dc9ab0a/resource/"
        "cef193d5-0bd2-4e8d-8a69-275c50288875/download/2017-yl-mahalle-bazl-bina-saylar.csv",
    # Kapasite analizi (04) icin: yalnizca Istanbul geneli toplamlar yayinlaniyor
    "itfaiye_arac_sayisi.xlsx":
        "https://data.ibb.gov.tr/dataset/2f9b302f-ff4b-45d0-a7f8-ea4450916dd3/resource/"
        "c9753e01-e359-46f0-8eac-77519a6a40c8/download/itfai.arac.say.24.xlsx",
    "itfaiye_istasyon_sayisi.xlsx":
        "https://data.ibb.gov.tr/dataset/f8e8f165-f927-4d29-a79a-a53dfc0093d1/resource/"
        "7ade1441-274e-4f2b-aad4-6a7d628d94e9/download/itf.istanyon-says_2022.xlsx",
    "itfaiye_personel_sayisi.xlsx":
        "https://data.ibb.gov.tr/dataset/cb310007-0753-49b4-afff-ee3ad6c11b51/resource/"
        "93bc893d-298b-4a05-929d-65c087718c3a/download/itfaiye-calan-says.xlsx",
}
KAYMAKAMLIK_PDF_URL = ("https://www.kadikoy.gov.tr/kurumlar/kadikoy.gov.tr/haberler/"
                       "Global/Toplanma-Alanlari/TOPLANMA-ALANLARI-18102021-2.pdf")
KAYMAKAMLIK_PDF = RAW / "kadikoy_kaymakamlik_toplanma_alanlari_2021.pdf"

OVERPASS_SUNUCULARI = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
OSM_ISIMLI = OSM / "kadikoy_isimli_alanlar.geojson"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
NOMINATIM_CACHE = RAW / "nominatim_cache.json"
USER_AGENT = "istanbul-deprem-yardim-rotasi/1.0 (acik kaynak arastirma)"

# Mudahale tesisleri ilce sinirinin ne kadar disindan da alinsin?
# (komsu ilcedeki istasyon/hastane Kadikoy'e daha yakin olabilir)
TAMPON_ITFAIYE_M = 4000
TAMPON_HASTANE_M = 2000
TAMPON_112_M = 4000
TAMPON_ACIL_YOL_M = 4500  # 00_veri_indir.py'deki yol agi tamponuyla ayni

# Deprem aninda travma hastasi kabul edebilecek genel hastane kategorileri
HASTANE_KATEGORILERI = {
    "Devlet Hastanesi", "Eğitim Araştırma Hastanesi", "Şehir Hastanesi",
    "Özel Hastane", "Üniversite Hastanesi",
}
# Bu kategorilerde olup genel acil hizmeti vermeyen birimler / bozuk kayitlar
HASTANE_HARIC = re.compile(
    # DIKKAT: "göz" tek basina yazilirsa "Göztepe"yi de eler -> \bgöz\b
    r"poliklini|polikinli|diş|\bgöz\b|veni vidi|kulak burun|onkoloji|ek hizmet|"
    r"semt|ruh ve sinir|psikiyatri|moodist|papatya|medient|fizik tedavi|"
    r"dispanser|diyabet|klini|acil servis$|^istanbul (şehir|devlet)$",
    re.I)
KATEGORI_ONCELIK = ["Şehir Hastanesi", "Eğitim Araştırma Hastanesi",
                    "Devlet Hastanesi", "Üniversite Hastanesi", "Özel Hastane"]


def log(msg):
    print(msg, flush=True)


def http_getir(url, deneme=5, **kw):
    for i in range(deneme):
        try:
            r = requests.get(url, timeout=180, headers={"User-Agent": USER_AGENT}, **kw)
            r.raise_for_status()
            return r
        except requests.exceptions.RequestException as e:
            if i == deneme - 1:
                raise
            log(f"   ! {type(e).__name__}, {10 * (i + 1)} sn sonra tekrar...")
            time.sleep(10 * (i + 1))


def overpass(sorgu, deneme=8):
    bekle = 20
    for i in range(deneme):
        url = OVERPASS_SUNUCULARI[i % len(OVERPASS_SUNUCULARI)]
        try:
            r = requests.post(url, data={"data": sorgu}, timeout=200,
                              headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            return r.json()["elements"]
        except (requests.exceptions.RequestException, ValueError) as e:
            if i == deneme - 1:
                raise
            log(f"   ! {url.split('/')[2]} yanit vermedi ({type(e).__name__}), "
                f"{bekle} sn sonra tekrar...")
            time.sleep(bekle)
            bekle = min(bekle * 2, 120)


# -----------------------------------------------------------------
# ISIM KARSILASTIRMA
# -----------------------------------------------------------------
def sade(s) -> str:
    """Karsilastirma icin: Turkce kucuk harf, aksansiz, sadece harf/rakam/bosluk."""
    s = str(s).replace("I", "ı").replace("İ", "i").lower()
    s = s.translate(str.maketrans("çğıöşüâî", "cgiosuai"))
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


GENEL_KELIMELER = {"park", "parki", "parklari", "bahcesi", "bahce", "alan", "alani",
                   "yesil", "yesi", "avlusu", "yani", "karsisi", "on", "onu", "mh",
                   "ve", "kadikoy", "istanbul", "ozel", "cocuk", "oyun", "tc"}


def _normalle(s):
    s = sade(s)
    s = re.sub(r"\borta okulu\b", "ortaokulu", s)
    s = re.sub(r"\bcami\b", "camii", s)
    return s.replace("anadalu", "anadolu")


def anahtar_kelimeler(s):
    # Rakamlar tek haneli olsa da korunur ("Barış-1" ile "Barış-2" ayri kalsin)
    return {k for k in _normalle(s).split()
            if k not in GENEL_KELIMELER and (len(k) > 1 or k.isdigit())}


# Isimden cikarilan alan tipi: "X Parki" bir camiyle, "Y Okulu" bir parkla
# eslesmemeli. Iki tarafta da tip biliniyorsa en az biri ortak olmali.
TIP_KELIMELERI = {
    "park": r"\bpark|bahce|koru|yesil|cayir",
    "okul": r"okul|lise|kolej|universite|fakulte|egitim merkezi",
    "cami": r"\bcami|dergah",
    "otopark": r"otopark",
    "pazar": r"pazar",
    "spor": r"\bspor|saha|tenis|basket|sporium",
}
KATEGORI_TIPLERI = {
    "leisure=park": {"park"}, "leisure=garden": {"park"},
    "leisure=playground": {"park"}, "leisure=common": {"park"},
    "leisure=nature_reserve": {"park"}, "landuse=grass": {"park"},
    "landuse=recreation_ground": {"park"}, "ibb_yesil_alan": {"park"},
    "leisure=pitch": {"spor", "park"}, "leisure=sports_centre": {"spor"},
    "leisure=stadium": {"spor"}, "leisure=track": {"spor"},
    "amenity=school": {"okul"}, "amenity=college": {"okul"},
    "amenity=university": {"okul"}, "amenity=kindergarten": {"okul"},
    "building=school": {"okul"}, "amenity=community_centre": {"okul"},
    "amenity=place_of_worship": {"cami"}, "building=mosque": {"cami"},
    "landuse=religious": {"cami"},
    "amenity=parking": {"otopark"}, "amenity=marketplace": {"pazar"},
}


def isim_tipleri(ad):
    s = _normalle(ad)
    return {t for t, desen in TIP_KELIMELERI.items() if re.search(desen, s)}


def tip_uyumlu(hedef_ad, kategori):
    """kategori: 'osm:leisure=park', 'ibb_yesil_alan', 'nominatim:amenity=school'"""
    a = isim_tipleri(hedef_ad)
    b = KATEGORI_TIPLERI.get(kategori.split(":", 1)[-1])
    return not a or b is None or bool(a & b)


def isim_uyumu(hedef, aday):
    """0-1 arasi isim benzerligi. Ya metinler cok benzer olmali ya da PDF'teki
    ayirt edici kelimelerin hepsi adayin isminde gecmeli."""
    a, b = anahtar_kelimeler(hedef), anahtar_kelimeler(aday)
    if not a or not b:
        return 0.0
    oran = difflib.SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    if a <= b:
        return max(oran, 0.9)
    jaccard = len(a & b) / len(a | b)
    return max(oran if oran >= 0.85 else 0.0, jaccard if jaccard >= 0.6 else 0.0)


ESIK_ISIM = 0.6


# -----------------------------------------------------------------
# 0) EKSIK HAM DOSYALARI INDIR
# -----------------------------------------------------------------
def kaynaklari_indir():
    log("0/5 - Ham kaynaklar kontrol ediliyor...")
    IBB.mkdir(parents=True, exist_ok=True)
    for ad, url in IBB_KAYNAKLAR.items():
        yol = IBB / ad
        if not yol.exists():
            log(f"   indiriliyor: {ad}")
            yol.write_bytes(http_getir(url).content)
    if not KAYMAKAMLIK_PDF.exists():
        log("   indiriliyor: Kaymakamlik toplanma alanlari PDF")
        KAYMAKAMLIK_PDF.write_bytes(http_getir(KAYMAKAMLIK_PDF_URL).content)


def ilce_ve_mahalleler():
    ilceler = gpd.read_file(OSM / "istanbul_ilceler.geojson")
    mah = gpd.read_file(OSM / "istanbul_mahalleler.geojson")
    ilce = ilceler[ilceler["ilce"] == ILCE]
    mah = mah[mah["ilce"] == ILCE].copy()
    mah["anahtar"] = mah["mahalle"].map(lambda s: sade(s).replace(" ", ""))
    return ilce, mah


def tampon(gdf, metre):
    return gdf.to_crs(UTM).buffer(metre).to_crs(4326).union_all()


def osm_isimli_alanlar(mah):
    """Kadikoy'deki isimli park, okul, cami, otopark, pazar, spor alani vb.
    OSM nesnelerini TEK Overpass sorgusuyla indirir (dosyaya onbelleklenir;
    yenilemek icin data/raw/osm/kadikoy_isimli_alanlar.geojson'u silin)."""
    if OSM_ISIMLI.exists():
        return gpd.read_file(OSM_ISIMLI)
    b = mah.total_bounds
    bbox = f"{b[1] - 0.03},{b[0] - 0.03},{b[3] + 0.03},{b[2] + 0.03}"
    amenity = ("school|kindergarten|college|university|place_of_worship|parking|"
               "marketplace|community_centre|hospital|ambulance_station")
    sorgu = f"""[out:json][timeout:180];
    (
      nwr["name"]["leisure"]({bbox});
      nwr["name"]["amenity"~"^({amenity})$"]({bbox});
      nwr["name"]["landuse"~"^(grass|recreation_ground|retail|religious)$"]({bbox});
      nwr["name"]["shop"="mall"]({bbox});
      nwr["name"]["building"~"^(school|mosque|train_station)$"]({bbox});
      nwr["emergency"~"^(ambulance_station|assembly_point)$"]({bbox});
    );
    out center tags;"""
    log("   OSM'den isimli alanlar indiriliyor (Overpass)...")
    kayit = []
    for e in overpass(sorgu):
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        if lat is None:
            continue
        t = e.get("tags", {})
        kategori = next((f"{k}={t[k]}" for k in ("emergency", "leisure", "amenity",
                                                  "landuse", "shop", "building")
                         if k in t), "")
        kayit.append({"osm": f"{e['type']}/{e['id']}", "name": t.get("name", ""),
                      "kategori": kategori, "geometry": Point(lon, lat)})
    g = gpd.GeoDataFrame(kayit, crs=4326)
    g.to_file(OSM_ISIMLI, driver="GeoJSON")
    log(f"   {len(g)} isimli OSM nesnesi kaydedildi.")
    return g


# -----------------------------------------------------------------
# 1) TOPLANMA ALANI LISTESINI PDF'TEN OKU
# -----------------------------------------------------------------
def pdf_listesi():
    import pypdf
    metin = "\n".join(p.extract_text() for p in pypdf.PdfReader(KAYMAKAMLIK_PDF).pages)
    kayitlar = []
    for satir in metin.splitlines():
        satir = satir.strip()
        m = re.match(r"^(\d+)\s+(.+?)\s+Mh\.\s+(.+)$", satir)
        if m:
            kayitlar.append({"sn": int(m[1]), "mahalle_pdf": m[2].strip(),
                             "ad": m[3].strip()})
        elif kayitlar and satir and "TOPLANMA ALAN" not in satir.upper() \
                and not satir.startswith("SN "):
            kayitlar[-1]["ad"] += " " + satir   # alt satira tasan isim
    df = pd.DataFrame(kayitlar)
    df["mahalle_anahtar"] = df["mahalle_pdf"].map(lambda s: sade(s).replace(" ", ""))
    return df


# -----------------------------------------------------------------
# 2) IBB YESIL ALANLARI + OSM ISIMLI ALANLARLA ESLESTIR
# -----------------------------------------------------------------
def aday_havuzu(mah):
    yesil = gpd.read_file(IBB / "kentsel_acik_yesil_alanlar.geojson")
    yesil = yesil.drop(columns=[c for c in ["WKT_GEOM"] if c in yesil])
    yesil = yesil[yesil.intersects(mah.union_all())].copy()
    # Refuj / kavsak gibi toplanmaya uygun olmayan seritleri ele
    yesil = yesil[~yesil["TUR"].str.contains("Refüj|Kavşak", na=False)]
    yesil = gpd.GeoDataFrame({
        "ad": yesil["MAHALLE"].values, "kaynak_tur": "ibb_yesil_alan",
        "alan_m2": yesil.to_crs(UTM).area.round().values},
        geometry=yesil.geometry.representative_point().values, crs=4326)
    osm = osm_isimli_alanlar(mah)
    osm = gpd.GeoDataFrame({"ad": osm["name"].values,
                            "kaynak_tur": ("osm:" + osm["kategori"]).values,
                            "alan_m2": None}, geometry=osm.geometry.values, crs=4326)
    # IBB yesil alanlari once gelir: esit puanda poligonu (m2) olan tercih edilir
    return gpd.GeoDataFrame(pd.concat([yesil, osm], ignore_index=True), crs=4326)


def havuzla_eslestir(df, mah):
    havuz = aday_havuzu(mah)
    sonuc = {}
    for i, r in df.iterrows():
        m_poli = mah.loc[mah["anahtar"] == r["mahalle_anahtar"]]
        if m_poli.empty:
            continue
        adaylar = havuz[havuz.within(tampon(m_poli, 150))]
        en_iyi, en_skor = None, 0.0
        for j, a in adaylar.iterrows():
            if not tip_uyumlu(r["ad"], a["kaynak_tur"]):
                continue
            skor = isim_uyumu(r["ad"], a["ad"])
            if skor >= ESIK_ISIM and skor > en_skor:
                en_iyi, en_skor = j, skor
        if en_iyi is not None:
            a = havuz.loc[en_iyi]
            sonuc[i] = {"geometry": a.geometry, "alan_m2": a["alan_m2"],
                        "eslesen_ad": a["ad"], "isim_skoru": round(en_skor, 2),
                        "yontem": a["kaynak_tur"]}
    return sonuc


# -----------------------------------------------------------------
# 3) KALANLARI NOMINATIM ILE BUL
# -----------------------------------------------------------------
def nominatim_ara(sorgu, viewbox, cache):
    if sorgu in cache:
        return cache[sorgu]
    time.sleep(1.1)  # Nominatim kullanim politikasi: en fazla 1 istek/sn
    r = http_getir(NOMINATIM, params={
        "q": sorgu, "format": "jsonv2", "limit": 5, "countrycodes": "tr",
        "viewbox": viewbox, "bounded": 1})
    cache[sorgu] = r.json()
    return cache[sorgu]


def sorgu_varyantlari(ad, mahalle):
    temiz = re.sub(r"\(.*?\)", "", ad)
    kisa = re.sub(r"\b(Bahçesi|Avlusu|Önü|Yanı|ve Boş Arazi|ve Yanı Parkı)\b", "",
                  temiz, flags=re.I)
    kisa = re.sub(r"\s+", " ", kisa).strip()
    v = [f"{temiz}, {mahalle}, Kadıköy, İstanbul", f"{kisa}, Kadıköy, İstanbul"]
    return list(dict.fromkeys(v))


def nominatim_eslestir(df, mah, bulunanlar):
    cache = json.loads(NOMINATIM_CACHE.read_text(encoding="utf-8")) \
        if NOMINATIM_CACHE.exists() else {}
    b = mah.total_bounds
    viewbox = f"{b[0] - 0.01},{b[3] + 0.01},{b[2] + 0.01},{b[1] - 0.01}"
    sonuc = {}
    try:
        for i, r in df.iterrows():
            if i in bulunanlar:
                continue
            m_poli = mah.loc[mah["anahtar"] == r["mahalle_anahtar"]]
            if m_poli.empty:
                continue
            bolge = tampon(m_poli, 150)
            for sorgu in sorgu_varyantlari(r["ad"], r["mahalle_pdf"]):
                bulundu = None
                for aday in nominatim_ara(sorgu, viewbox, cache):
                    p = Point(float(aday["lon"]), float(aday["lat"]))
                    ad = aday.get("name") or aday.get("display_name", "").split(",")[0]
                    skor = isim_uyumu(r["ad"], ad)
                    kategori = f"{aday.get('category')}={aday.get('type')}"
                    if p.within(bolge) and skor >= ESIK_ISIM \
                            and tip_uyumlu(r["ad"], kategori):
                        bulundu = (p, aday, ad, skor)
                        break
                if bulundu:
                    p, aday, ad, skor = bulundu
                    sonuc[i] = {"geometry": p, "alan_m2": None, "eslesen_ad": ad,
                                "isim_skoru": round(skor, 2),
                                "yontem": f"nominatim:{aday.get('category')}="
                                          f"{aday.get('type')}"}
                    break
    finally:
        NOMINATIM_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    return sonuc


# Excel (CSV degil): Turkce Excel ondalik virgulu CSV ayiriciyla karistirip
# koordinatlari bozuyor.
ELLE_XLSX = PROJE / "data" / "manual" / "toplanma_alanlari_elle_konum.xlsx"
ELLE_KOLONLAR = {"SN": "sn", "Enlem (lat)": "lat", "Boylam (lon)": "lon",
                 "Not": "not", "Doğrulama": "dogrulama",
                 "Doğrulama Notu": "dogrulama_notu"}


def elle_konumlar(df, mah):
    """data/manual/toplanma_alanlari_elle_konum.xlsx'ten elle girilen konumlar.
    Kolonlar: SN, Mahalle, Toplanma Alanı Adı, Enlem (lat), Boylam (lon), Not,
    Doğrulama (Doğrulandı / Doğrulanmadı / Koordinat yok), Doğrulama Notu.
    Bu dosya script tarafindan ASLA uzerine yazilmaz; yoksa bir kez olusturulur."""
    if not ELLE_XLSX.exists():
        return {}
    e = pd.read_excel(ELLE_XLSX, dtype=str).rename(columns=ELLE_KOLONLAR).fillna("")
    sonuc = {}
    for _, r in e.iterrows():
        lat = str(r.get("lat", "")).replace(",", ".").strip()
        lon = str(r.get("lon", "")).replace(",", ".").strip()
        if not lat or not lon:
            continue
        try:
            p = Point(float(lon), float(lat))
        except ValueError:
            log(f"   ! elle konum okunamadi (sn={r['sn']}): {lat}, {lon}")
            continue
        satir = df.index[df["sn"] == int(r["sn"])]
        if satir.empty:
            log(f"   ! elle konum: sn={r['sn']} listede yok, atlandi")
            continue
        i = satir[0]
        m_poli = mah.loc[mah["anahtar"] == df.at[i, "mahalle_anahtar"]]
        if not m_poli.empty and not p.within(tampon(m_poli, 300)):
            log(f"   ! UYARI sn={r['sn']} ({df.at[i, 'ad']}): girilen konum "
                f"{df.at[i, 'mahalle_pdf']} mahallesinin disinda - lat/lon yer "
                f"degistirmis olabilir mi?")
        dogrulandi = r.get("dogrulama", "Doğrulandı").strip() != "Doğrulanmadı"
        sonuc[i] = {"geometry": p, "alan_m2": None, "eslesen_ad": r.get("not") or None,
                    "isim_skoru": None, "yontem": "elle", "dogrulandi": dogrulandi,
                    "dogrulama_notu": r.get("dogrulama_notu") or None}
    return sonuc


def elle_sablonu_olustur(eksik):
    if ELLE_XLSX.exists():
        return
    ELLE_XLSX.parent.mkdir(parents=True, exist_ok=True)
    eksik.rename(columns={"sn": "SN", "mahalle_pdf": "Mahalle",
                          "ad": "Toplanma Alanı Adı"}).assign(**{
        "Enlem (lat)": "", "Boylam (lon)": "", "Not": "", "Doğrulama": "",
        "Doğrulama Notu": ""}).to_excel(ELLE_XLSX, sheet_name="Toplanma Alanları",
                                         index=False)
    log(f"   Elle doldurma sablonu olusturuldu: data/manual/{ELLE_XLSX.name}")


def toplanma_alanlari(mah):
    log("1/5 - Kaymakamlik toplanma alani listesi okunuyor...")
    df = pdf_listesi()
    eslesmeyen_mah = set(df["mahalle_anahtar"]) - set(mah["anahtar"])
    log(f"   {len(df)} alan, {df['mahalle_pdf'].nunique()} mahalle"
        + (f" (OSM'de karsiligi olmayan: {eslesmeyen_mah})" if eslesmeyen_mah else ""))

    log("2/5 - IBB yesil alanlari + OSM isimli alanlarla eslestiriliyor...")
    bul = havuzla_eslestir(df, mah)
    log(f"   {len(bul)} alan eslesti.")

    log("3/5 - Kalanlar Nominatim ile araniyor (1 istek/sn)...")
    bul_n = nominatim_eslestir(df, mah, bul)
    log(f"   {len(bul_n)} alan Nominatim ile bulundu.")
    bul.update(bul_n)

    # Elle girilen konumlar her zaman otomatik eslesmenin onune gecer
    elle = elle_konumlar(df, mah)
    bul.update(elle)
    if elle:
        n_dog = sum(v["dogrulandi"] for v in elle.values())
        log(f"   {len(elle)} alan elle girilen konumdan alindi ({ELLE_XLSX.name}): "
            f"{n_dog} dogrulanmis, {len(elle) - n_dog} dogrulanmamis.")

    for alan in ("yontem", "eslesen_ad", "alan_m2", "isim_skoru", "dogrulama_notu"):
        df[alan] = df.index.map(lambda i, a=alan: bul.get(i, {}).get(a))
    # Otomatik eslesmeler isim + mahalle kontrolunden gectigi icin dogrulanmis sayilir
    df["dogrulandi"] = df.index.map(lambda i: bul.get(i, {}).get("dogrulandi", True))
    df["yontem"] = df["yontem"].fillna("bulunamadi")
    df["mahalle"] = df["mahalle_anahtar"].map(dict(zip(mah["anahtar"], mah["mahalle"])))

    bulunan = df[df.index.isin(list(bul))].copy()
    gdf = gpd.GeoDataFrame(bulunan, geometry=[bul[i]["geometry"] for i in bulunan.index],
                           crs=4326)
    gdf["kaynak"] = "Kadıköy Kaymakamlığı Toplanma Alanları Listesi (18.10.2021)"
    # dogrulandi=False olanlar haritada gosterilir ama rota analizinde KULLANILMAZ
    kolonlar = ["sn", "mahalle", "ad", "yontem", "eslesen_ad", "isim_skoru", "alan_m2",
                "dogrulandi", "dogrulama_notu", "kaynak", "geometry"]
    gdf[kolonlar].to_file(OUT / "kadikoy_toplanma_alanlari.geojson", driver="GeoJSON")
    eksik = df[~df.index.isin(list(bul))][["sn", "mahalle_pdf", "ad"]]
    eksik.to_csv(OUT / "kadikoy_toplanma_alanlari_eksik.csv",
                 index=False, encoding="utf-8-sig")
    elle_sablonu_olustur(eksik)
    n_dog = int(gdf["dogrulandi"].sum())
    log(f"   SONUC: {len(gdf)}/{len(df)} alan konumlandi ({n_dog} dogrulanmis, "
        f"{len(gdf) - n_dog} dogrulanmamis), {len(eksik)} alan eksik")
    return gdf, eksik


# -----------------------------------------------------------------
# 4) MUDAHALE TESISLERI
# -----------------------------------------------------------------
HASTANE_GENEL = re.compile(r"\b(ozel|hastanesi|hastane|hospital|sbu|sb|tc|saglik|"
                           r"bakanligi|egitim|ve|arastirma|istanbul|universitesi)\b")


def _hastane_cekirdek(ad):
    return re.sub(r"\s+", " ", HASTANE_GENEL.sub(" ", sade(ad))).strip()


def yakin_kopyalari_birlestir(gdf, metre, isim_kolonu, oncelik_kolonu):
    """Birbirine `metre`den yakin VE ismi benzeyen kayitlari tek kayda indirir.
    (Haydarpasa Numune ile Siyami Ersek gibi bitisik ama farkli hastaneler
    ayri kalir.)"""
    g = gdf.to_crs(UTM).copy()
    g["_uzun"] = -g[isim_kolonu].str.len()          # esit oncelikte uzun isim
    g = g.sort_values([oncelik_kolonu, "_uzun"])
    tutulan = []
    for i, r in g.iterrows():
        c = _hastane_cekirdek(r[isim_kolonu])
        kopya = any(
            r.geometry.distance(g.loc[j].geometry) <= metre and
            difflib.SequenceMatcher(None, c, _hastane_cekirdek(g.loc[j][isim_kolonu]))
            .ratio() >= 0.6
            for j in tutulan)
        if not kopya:
            tutulan.append(i)
    return gdf.loc[tutulan]


def mudahale_tesisleri(ilce, mah):
    log("4/5 - Mudahale tesisleri birlestiriliyor...")
    parcalar = []

    # Itfaiye (IBB). DIKKAT: kaynakta Koordinat(Y)=boylam, Koordinat(X)=enlem
    f = pd.read_excel(IBB / "itfaiye_istasyonlari_2025.xlsx")
    f = gpd.GeoDataFrame(f, geometry=gpd.points_from_xy(f["Koordinat(Y)"],
                                                        f["Koordinat(X)"]), crs=4326)
    f = f[f.within(tampon(ilce, TAMPON_ITFAIYE_M))]
    parcalar.append(gpd.GeoDataFrame({
        "ad": f["Birim"].str.replace(r"\s+", " ", regex=True).str.strip().values,
        "tur": "itfaiye", "alt_tur": f["Statü"].values, "ilce": f["İlçe"].values,
        "kaynak": "IBB İtfaiye İstasyon Konumları 2025"},
        geometry=f.geometry.values, crs=4326))

    # Saglik (IBB)
    s = pd.read_excel(IBB / "saglik_tesisleri.xlsx")
    s = gpd.GeoDataFrame(s, geometry=gpd.points_from_xy(s["Longitude"], s["Latitude"]),
                         crs=4326)
    h = s[s.within(tampon(ilce, TAMPON_HASTANE_M))
          & s["Alt Kategori"].isin(HASTANE_KATEGORILERI)
          & ~s["Sağlık Tesisi Adı"].str.strip().str.contains(HASTANE_HARIC, na=False)
          ].copy()
    h["oncelik"] = h["Alt Kategori"].map({k: i for i, k in enumerate(KATEGORI_ONCELIK)})
    h = yakin_kopyalari_birlestir(h, 300, "Sağlık Tesisi Adı", "oncelik")
    parcalar.append(gpd.GeoDataFrame({
        "ad": h["Sağlık Tesisi Adı"].values, "tur": "hastane",
        "alt_tur": h["Alt Kategori"].values,
        "ilce": h["İlçe Adı"].str.replace("İ", "i").str.title().values,
        "kaynak": "IBB Sağlık Kurum ve Kuruluşları"}, geometry=h.geometry.values,
        crs=4326))

    # 112 Acil Yardim Istasyonlari (IBB; ozel ambulans firmalari haric)
    a = s[s.within(tampon(ilce, TAMPON_112_M))
          & (s["Alt Kategori"] == "Acil Yardım İstasyonu")
          & s["Sağlık Tesisi Adı"].str.contains("Ambulans Servisi|112", na=False)]
    parcalar.append(gpd.GeoDataFrame({
        "ad": a["Sağlık Tesisi Adı"].values, "tur": "112_acil",
        "alt_tur": "Acil Yardım İstasyonu",
        "ilce": a["İlçe Adı"].str.replace("İ", "i").str.title().values,
        "kaynak": "IBB Sağlık Kurum ve Kuruluşları"}, geometry=a.geometry.values,
        crs=4326))

    # OSM'deki ambulans istasyonlari (IBB listesinde olmayanlar)
    osm_ad = osm_isimli_alanlar(mah)
    amb = osm_ad[osm_ad["kategori"].str.contains("ambulance_station", na=False)]
    amb = amb[amb.within(tampon(ilce, TAMPON_112_M))]
    parcalar.append(gpd.GeoDataFrame({
        "ad": amb["name"].replace("", "Ambulans istasyonu (isimsiz)").values,
        "tur": "112_acil", "alt_tur": "Ambulans istasyonu", "ilce": None,
        "kaynak": "OpenStreetMap"}, geometry=amb.geometry.values, crs=4326))

    # Polis (OSM - IBB'de yok). OSM tesis dosyasi genis yol agi alanini kapsar;
    # polisi yalnizca ilce + 700 m icinde tutuyoruz.
    o = gpd.read_file(OSM / "kadikoy_tesisler.geojson")
    p = o[(o["tur"] == "polis") & o.within(tampon(ilce, 700))]
    parcalar.append(gpd.GeoDataFrame({
        "ad": p["name"].fillna("Polis (isimsiz)").values, "tur": "polis",
        "alt_tur": None, "ilce": None, "kaynak": "OpenStreetMap"},
        geometry=p.geometry.values, crs=4326))

    t = gpd.GeoDataFrame(pd.concat(parcalar, ignore_index=True), crs=4326)
    t["ilce_ici"] = t.within(ilce.union_all())
    t.to_file(OUT / "kadikoy_mudahale_tesisleri.geojson", driver="GeoJSON")
    for tur, grup in t.groupby("tur"):
        log(f"   {tur:9s}: {len(grup):3d} (ilce ici {grup['ilce_ici'].sum()})")
    return t


# -----------------------------------------------------------------
# 5) 1. DERECE ACIL ULASIM YOLLARI
# -----------------------------------------------------------------
def acil_yollar(ilce):
    log("5/5 - 1. derece acil ulasim yollari kirpiliyor...")
    y = gpd.read_file(IBB / "acil_ulasim_yollari.geojson")
    # Yol agi kadar genis al (00_veri_indir.py TAMPON_METRE): komsu ilcelerden
    # gelen ekiplerin kullandigi acil yollar da isaretlensin
    y = y[y.intersects(tampon(ilce, TAMPON_ACIL_YOL_M))]
    y = y[["YOL_ISMI", "ILCE_ADI", "MAHALLE_ADI", "UZUNLUK", "TIP", "UKOME_GIRIS",
           "geometry"]]
    y.to_file(OUT / "kadikoy_acil_ulasim_yollari.geojson", driver="GeoJSON")
    log(f"   {len(y)} yol parcasi, toplam {y.to_crs(UTM).length.sum() / 1000:.1f} km")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    kaynaklari_indir()
    ilce, mah = ilce_ve_mahalleler()
    toplanma_alanlari(mah)
    mudahale_tesisleri(ilce, mah)
    acil_yollar(ilce)
    log("\nTAMAMLANDI.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
