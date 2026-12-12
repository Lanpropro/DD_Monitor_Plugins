"""Bundle the DDCut browser prototype as a local, self-contained HTML file."""

import base64
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1] / "design" / "ddcut"


def bundle() -> str:
    html = (ROOT / "index.html").read_text(encoding="utf-8")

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
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/DDCut.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(bundle(), encoding="utf-8")
    print(target.resolve())
