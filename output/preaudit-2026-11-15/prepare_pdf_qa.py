"""Prepare a contact sheet and pending visual receipt from already rendered pages."""
import hashlib
import json
import math
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps
from pypdf import PdfReader

folder = Path(sys.argv[1])
qa = Path(sys.argv[2]) if len(sys.argv) > 2 else folder / 'qa'
pages = len(PdfReader(folder / 'report.pdf').pages)
files = sorted(qa.glob('page-*.png'))
assert len(files) == pages
assert not (qa / 'receipt.json').exists()
sheet = Image.new('RGB', (1600, math.ceil(pages/4)*600), '#dddddd')
draw = ImageDraw.Draw(sheet)
for index, file in enumerate(files):
    with Image.open(file) as source:
        page = ImageOps.contain(source.convert('RGB'), (390, 565))
    sheet.paste(page, ((index % 4)*400+5, (index//4)*600+25))
    draw.text(((index % 4)*400+7, (index//4)*600+5), file.stem, fill='black')
sheet.save(qa / 'contact-sheet.png')
engine = json.loads((folder / 'results.json').read_text(encoding='utf8'))['engine_provenance']
receipt = dict(pdf_path=str((folder/'report.pdf').resolve()),
               pdf_sha256=hashlib.sha256((folder/'report.pdf').read_bytes()).hexdigest(),
               pages=pages, rendered_pages=len(files), engine_provenance=engine,
               visual_review='PENDING', reviewed_all_pages=False)
(qa / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
print(json.dumps({'folder': str(folder), 'pages': pages, 'rendered': len(files)}))
