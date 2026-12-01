# -*- coding: utf-8 -*-
"""
MERKEZI PARAMETRE TABLOSU

Tum fiziksel / davranissal model parametreleri data/parametreler.csv'de:
kaynak turu (veri / literatur / literatur_yontem / varsayim), kaynak, gerekce
ve dusuk / orta / yuksek degerler. Scriptler degerleri P("AD") ile okur;
varsayilan "orta".

Gecersiz kilma (duyarlilik analizi icin), ortam degiskenleriyle:
  DEPREM_PARAMETRE="KURTARMA_SAAT=12;AGIR_PAYI=0.5"   tek tek deger ver
  DEPREM_DUZEY="KURTARMA_SAAT=yuksek"                tabloda duzey sec
  DEPREM_SENARYO="kotumser" | "iyimser"              tum parametreleri
                                                     kotumser / iyimser uca cek
"""

import csv
import os
from pathlib import Path

TABLO = Path(__file__).resolve().parent.parent / "data" / "parametreler.csv"
_tablo = None


def tablo():
    global _tablo
    if _tablo is None:
        with open(TABLO, encoding="utf-8") as f:
            _tablo = {r["parametre"]: r for r in csv.DictReader(f)}
    return _tablo


def _sayi(x):
    x = float(x)
    return int(x) if x.is_integer() and "." not in str(x) else x


def _ortam(ad):
    sonuc = {}
    for parca in os.environ.get(ad, "").split(";"):
        if "=" in parca:
            k, v = parca.split("=", 1)
            sonuc[k.strip()] = v.strip()
    return sonuc


def duzey_degeri(ad, duzey):
    r = tablo()[ad]
    return float(r[duzey])


def P(ad):
    """Parametrenin gecerli degeri (orta, ya da ortam degiskeniyle gecersiz kilinmis)."""
    r = tablo().get(ad)
    if r is None:
        raise KeyError(f"{ad} data/parametreler.csv'de yok")
    deger = _ortam("DEPREM_PARAMETRE")
    if ad in deger:
        return float(deger[ad])
    duzey = _ortam("DEPREM_DUZEY")
    if ad in duzey:
        return float(r[duzey[ad]])
    senaryo = os.environ.get("DEPREM_SENARYO", "").strip()
    if senaryo in ("kotumser", "iyimser") and r["kotumser"]:
        uc = r["kotumser"] if senaryo == "kotumser" else \
            {"dusuk": "yuksek", "yuksek": "dusuk"}[r["kotumser"]]
        return float(r[uc])
    return float(r["orta"])


def etkin_gecersiz_kilmalar():
    """Log icin: hangi parametreler orta degerden farkli?"""
    fark = {}
    for ad, r in tablo().items():
        v = P(ad)
        if abs(v - float(r["orta"])) > 1e-12:
            fark[ad] = v
    return fark
