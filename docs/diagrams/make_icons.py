"""diagrams에 없는 서비스 로고를 PNG 아이콘으로 (Simple Icons, Langfuse 공식 저장소). 한 번 만들어 커밋해 둔다."""
import urllib.request
from pathlib import Path

import cairosvg

OUT = Path(__file__).with_name("icons")
SIMPLE = "https://cdn.jsdelivr.net/npm/simple-icons@13.21.0/icons/{}.svg"
BRANDS = {"streamlit": "FF4B4B", "prefect": "024DFD", "minio": "C72E49", "nvidia": "76B900"}

for name, color in BRANDS.items():
    svg = urllib.request.urlopen(SIMPLE.format(name)).read().decode()
    svg = svg.replace("<svg ", f'<svg fill="#{color}" ', 1)
    cairosvg.svg2png(bytestring=svg.encode(), write_to=str(OUT / f"{name}.png"), output_width=256, output_height=256)
urllib.request.urlretrieve("https://raw.githubusercontent.com/langfuse/langfuse/main/web/public/icon256.png",
                           OUT / "langfuse.png")
print(sorted(p.name for p in OUT.iterdir()))
