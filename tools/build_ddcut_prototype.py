"""Bundle the DDCut browser prototype as a local, self-contained HTML file."""

import argparse
import base64
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1] / "design" / "ddcut"


def bundle(*, navigation=False) -> str:
    html = (ROOT / ("navigation.html" if navigation else "index.html")).read_text(encoding="utf-8")

    def include(match):
        filename = match.group(1)
        content = (ROOT / filename).read_text(encoding="utf-8")
        if filename.endswith(".css"):
            return f"<style>\n{content}</style>"
        return "<script>\n" + content.replace("</script", r"<\/script") + "\n</script>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', include, html)
    html = re.sub(r'<script src="([^"]+)"></script>', include, html)
    assets = []
    for name, image in (("clipSheet", "clips.png"), ("radioImage", "radio.png")):
        data = base64.b64encode((ROOT / "assets" / image).read_bytes()).decode("ascii")
        assets.append(f'window.{name}="data:image/png;base64,{data}";')
    license_text = (ROOT / "assets" / "lucide-LICENSE.txt").read_text(encoding="utf-8")
    return html.replace("<script>DD.start();", f"<!--\n{license_text}\n-->\n<script>" + "".join(assets) + "DD.start();")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--navigation", action="store_true", help="Build the navigation comparison instead of the main preview.")
    args = parser.parse_args()
    target = args.output or Path("dist/DDCut-navigation.html" if args.navigation else "dist/DDCut.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(bundle(navigation=args.navigation), encoding="utf-8")
    print(target.resolve())
