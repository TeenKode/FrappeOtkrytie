"""Check the raw PDF emitted by the two locally rebuilt native executables."""
from pathlib import Path
import sys

from overlay import MARKER

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from pdf_renderer_smoke import validate_pdf

kind, path = sys.argv[1:]
if kind not in {"original", "relinked"}:
    raise SystemExit("Unknown synthetic PDF phase")
w, h, producer = validate_pdf("stored-legacy-wkhtmltopdf", "application/pdf", Path(path).read_bytes())
if not producer.startswith("Qt ") or (MARKER in producer) != (kind == "relinked"):
    raise SystemExit(f"{kind}: unexpected PDF producer {producer!r}")
print(f"{kind}: A4 {w:.1f}x{h:.1f} pt / Cyrillic OK / producer={producer}")
