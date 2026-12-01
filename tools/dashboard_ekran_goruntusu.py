# -*- coding: utf-8 -*-
"""
Calisan Streamlit panelinin ekran goruntulerini docs/img/ altina kaydeder.

    python -m streamlit run app/dashboard.py      # once paneli baslat
    python tools/dashboard_ekran_goruntusu.py     # sonra goruntuleri al

Bilgisayarda kurulu Microsoft Edge kullanilir (playwright, channel="msedge").
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8501"
CIKTI = Path(__file__).resolve().parent.parent / "docs" / "img"
CIKTI.mkdir(parents=True, exist_ok=True)
BEKLE_MS = 7000


def bekle(sayfa, ms=BEKLE_MS):
    sayfa.wait_for_timeout(ms)
    # Streamlit "Running..." gostergesi kaybolana kadar bekle
    sayfa.wait_for_function(
        "!document.querySelector('[data-testid=\"stStatusWidget\"] [data-testid=\"stStatusWidgetRunningIcon\"]')",
        timeout=120_000)


def sec_kenar(sayfa, sira, metin):
    kutu = sayfa.locator('[data-testid="stSidebar"] [data-testid="stSelectbox"]').nth(sira)
    kutu.click()
    sayfa.wait_for_timeout(800)
    sayfa.keyboard.press("Control+A")
    sayfa.keyboard.type(metin)
    sayfa.wait_for_timeout(800)
    sayfa.get_by_role("option").filter(has_text=metin).first.click()
    bekle(sayfa)


def bolum(sayfa, ad):
    sayfa.get_by_text(ad, exact=True).first.click()
    bekle(sayfa)


def kaydir(sayfa, secici, sira=0):
    sayfa.locator(secici).nth(sira).evaluate("e => e.scrollIntoView({block: 'start'})")
    sayfa.wait_for_timeout(1500)


def yeni_sayfa(tarayici, yukseklik=1000):
    s = tarayici.new_page(viewport={"width": 1440, "height": yukseklik}, device_scale_factor=1)
    s.goto(URL)
    s.wait_for_selector('[data-testid="stSidebar"]', timeout=120_000)
    bekle(s)
    return s


def kaydet(sayfa, ad):
    sayfa.screenshot(path=str(CIKTI / ad))
    print("kaydedildi:", CIKTI / ad)


with sync_playwright() as p:
    tarayici = p.chromium.launch(channel="msedge", headless=True)

    # 1) Genel bakis - tum Kadikoy
    s = yeni_sayfa(tarayici, 1050)
    kaydet(s, "dashboard_genel_bakis.png")

    # 2) Harita - LSY tsunami senaryosu
    s = yeni_sayfa(tarayici, 1050)
    sec_kenar(s, 0, "LSY")
    bolum(s, "🗺️ Harita")
    s.wait_for_timeout(5000)
    kaydir(s, 'h3')
    kaydet(s, "dashboard_harita_tsunami.png")

    # 3) Rota karsilastirmasi - Fikirtepe, risk agirligi 600 sn
    s = yeni_sayfa(tarayici, 1250)
    sec_kenar(s, 1, "Fikirtepe")
    bolum(s, "🚒 Rota karşılaştırması")
    kaydirici = s.get_by_role("slider").first
    kaydirici.focus()
    for _ in range(16):  # 120 -> 600 sn (adim 30)
        s.keyboard.press("ArrowRight")
    bekle(s, 9000)
    kaydir(s, 'h3')
    kaydet(s, "dashboard_rota_karsilastirma.png")

    # 4) Ekip dagitimi
    s = yeni_sayfa(tarayici, 1050)
    bolum(s, "👷 Ekip dağıtımı")
    kaydir(s, 'h3')
    kaydet(s, "dashboard_ekip_dagitimi.png")
    kaydir(s, 'h4')
    kaydet(s, "dashboard_ya_olursa.png")

    # 5) Monte Carlo
    s = yeni_sayfa(tarayici, 1050)
    bolum(s, "🎲 Monte Carlo")
    kaydir(s, 'h3')
    kaydet(s, "dashboard_monte_carlo.png")

    tarayici.close()
