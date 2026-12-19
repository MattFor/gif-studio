"""Write a 4-frame GIF and animated WebP for the release smoke tests of the frozen viewer."""

from pathlib import Path
import sys

from PIL import Image

out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
out.mkdir(parents=True, exist_ok=True)
frames = [Image.new("RGB", (32, 24), (i * 60, 90, 160)) for i in range(4)]
for name in ("smoke.gif", "smoke.webp"):
	frames[0].save(out / name, save_all=True, append_images=frames[1:], duration=80, loop=0)
	print(out / name)
