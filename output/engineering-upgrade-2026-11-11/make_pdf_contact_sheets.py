"""Layout review sheets from every rendered report page; originals retained."""

from pathlib import Path
from PIL import Image, ImageDraw

folder = Path(__file__).resolve().parent / "live-neo-release/qa"
pages = sorted((folder / "pages").glob("page-*.png"))
for start in range(0, len(pages), 8):
    sheet = Image.new("RGB", (1320, 980), "#d1d5db")
    painter = ImageDraw.Draw(sheet)
    for offset, path in enumerate(pages[start:start + 8]):
        page = Image.open(path).convert("RGB")
        page.thumbnail((310, 445))
        x, y = 10 + offset % 4 * 330, 25 + offset // 4 * 485
        sheet.paste(page, (x, y))
        painter.text((x, y - 18), path.stem, fill="black")
    sheet.save(folder / f"contact-{start // 8 + 1:02d}.png")
print(f"Rendered {len(pages)} pages into {(len(pages) + 7) // 8} contact sheets")

