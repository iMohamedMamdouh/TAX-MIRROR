"""Builds docs/report/TAX-MIRROR-system-report.pdf (Arabic, RTL) from report.html with WeasyPrint.

    cd backend && .venv/bin/python ../docs/report/build_report.py
"""

from pathlib import Path

from weasyprint import HTML

HERE = Path(__file__).resolve().parent
FONTS = HERE.parents[1] / "backend" / "app" / "report" / "fonts"
LOGO = HERE.parents[1] / "frontend" / "public" / "logo.svg"


def fonts_css() -> str:
    faces = []
    for weight in (400, 700):
        for subset, family in (("arabic", "Cairo Arabic"), ("latin", "Cairo Latin")):
            path = (FONTS / f"cairo-{subset}-{weight}.ttf").as_uri()
            faces.append(f"@font-face{{font-family:'{family}';font-weight:{weight};src:url('{path}');}}")
    return "\n".join(faces)


def main() -> None:
    html = (HERE / "report.html").read_text(encoding="utf-8")
    html = html.replace("/*FONTS*/", fonts_css())
    logo = LOGO.read_text(encoding="utf-8") if LOGO.exists() else ""
    html = html.replace("<!--LOGO-->", logo)
    out = HERE / "TAX-MIRROR-system-report.pdf"
    HTML(string=html, base_url=str(HERE)).write_pdf(out)
    print(out)


if __name__ == "__main__":
    main()
