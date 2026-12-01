# -*- coding: utf-8 -*-
"""
README.md -> docs/README.pdf

Markdown'i HTML'e cevirir, Microsoft Edge (veya Chrome) ile basliksiz A4 PDF'e
yazdirir. Kullanim:
    python tools/readme_pdf.py
Gereken: pip install markdown ; sistemde Edge veya Chrome
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown

PROJE = Path(__file__).resolve().parent.parent
GIRDI = PROJE / "README.md"
HTML = PROJE / "docs" / "README.html"
PDF = PROJE / "docs" / "README.pdf"
TARAYICILAR = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "msedge", "google-chrome", "chromium", "chrome",
]

CSS = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
html { color-scheme: light; background: #fff; }
body { background: #fff; font-family: 'Segoe UI', 'Segoe UI Emoji', Arial, sans-serif;
       font-size: 10.5pt; line-height: 1.5; color: #1f2328; }
h1 { font-size: 20pt; border-bottom: 2px solid #d0d7de; padding-bottom: 6px; margin-top: 0; }
h2 { font-size: 14.5pt; border-bottom: 1px solid #d0d7de; padding-bottom: 4px; margin-top: 22px;
     page-break-after: avoid; }
h3 { font-size: 12pt; margin-top: 16px; page-break-after: avoid; }
table { border-collapse: collapse; margin: 8px 0 12px; font-size: 9.5pt; page-break-inside: avoid; }
th, td { border: 1px solid #d0d7de; padding: 4px 8px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
tr:nth-child(even) td { background: #fbfcfd; }
code { font-family: Consolas, monospace; font-size: 9pt; background: #f6f8fa; padding: 1px 4px;
       border-radius: 3px; }
pre { background: #f6f8fa; padding: 10px 12px; border-radius: 6px; white-space: pre-wrap;
      overflow-wrap: anywhere; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
blockquote { margin: 8px 0; padding: 4px 12px; color: #57606a; border-left: 4px solid #d0d7de; }
a { color: #0969da; text-decoration: none; word-break: break-word; }
hr { border: 0; border-top: 1px solid #d0d7de; margin: 18px 0; }
li { margin: 2px 0; }
li > p { margin: 4px 0; }
img { max-width: 100%; height: auto; display: block; margin: 8px auto; page-break-inside: avoid;
      border: 1px solid #d0d7de; border-radius: 4px; }
p > em:only-child { display: block; text-align: center; color: #57606a; font-size: 9pt; }
"""


def girinti_duzelt(md: str) -> str:
    """Python-Markdown ic ice icerik icin 4 bosluk ister; README 2 bosluk
    kullaniyor. Kod bloklari disindaki 2'nin katlari olan girintileri ikiye katla."""
    cikti, kod = [], False
    for satir in md.splitlines():
        if satir.lstrip().startswith("```"):
            kod = not kod
        if not kod:
            m = re.match(r"^( +)(\S.*)$", satir)
            if m and len(m.group(1)) % 2 == 0:
                satir = " " * (len(m.group(1)) * 2) + m.group(2)
            # Paragraftan ya da tablodan hemen sonra gelen liste maddesi, bos satir
            # yoksa paragrafa / tabloya yapistiriliyor (GitHub'da ayri madde):
            # araya bos satir koy
            liste = re.match(r"^\s*([-*+]|\d+\.)\s", satir)
            if liste and cikti and cikti[-1].strip() and \
                    not re.match(r"^\s*([-*+]|\d+\.)\s", cikti[-1]):
                cikti.append("")
        cikti.append(satir)
    return "\n".join(cikti)


def tarayici_bul():
    for t in TARAYICILAR:
        yol = shutil.which(t) or (t if Path(t).exists() else None)
        if yol:
            return yol
    raise SystemExit("Edge veya Chrome bulunamadi.")


def main():
    md = girinti_duzelt(GIRDI.read_text(encoding="utf-8"))
    govde = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])
    HTML.parent.mkdir(exist_ok=True)
    HTML.write_text(f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<base href="{PROJE.as_uri()}/">
<title>İstanbul Deprem Yardım Rota Analizi — Kadıköy</title><style>{CSS}</style></head>
<body>{govde}</body></html>""", encoding="utf-8")
    subprocess.run([tarayici_bul(), "--headless=new", "--disable-gpu",
                    "--no-pdf-header-footer", f"--print-to-pdf={PDF}", HTML.as_uri()],
                   check=True, capture_output=True)
    print(f"PDF: {PDF.relative_to(PROJE)} ({PDF.stat().st_size / 1e3:.0f} KB)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
