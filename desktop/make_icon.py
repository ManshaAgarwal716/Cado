"""Generate a simple avocado Finder icon with only the Python standard library."""
from pathlib import Path
import struct
import sys
import zlib

size = 1024
pixels = bytearray(size * size * 4)

def ellipse(cx, cy, rx, ry, color):
    for y in range(max(0, int(cy-ry)), min(size, int(cy+ry+1))):
        for x in range(max(0, int(cx-rx)), min(size, int(cx+rx+1))):
            if ((x-cx)/rx)**2 + ((y-cy)/ry)**2 <= 1:
                at = (y*size+x)*4
                pixels[at:at+4] = bytes(color)

# The face, eyes and pit echo the SVG mascot used throughout the React UI.
ellipse(512, 512, 480, 480, (246, 250, 228, 255))
ellipse(512, 525, 380, 443, (68, 112, 62, 255))
ellipse(512, 530, 330, 400, (138, 188, 85, 255))
ellipse(512, 530, 290, 365, (236, 240, 162, 255))
ellipse(512, 670, 172, 180, (119, 77, 49, 255))
ellipse(512, 670, 150, 157, (181, 113, 63, 255))
ellipse(420, 410, 32, 47, (38, 56, 41, 255))
ellipse(604, 410, 32, 47, (38, 56, 41, 255))
ellipse(430, 395, 10, 13, (255, 255, 255, 255))
ellipse(614, 395, 10, 13, (255, 255, 255, 255))
ellipse(375, 468, 46, 22, (237, 167, 160, 255))
ellipse(649, 468, 46, 22, (237, 167, 160, 255))
for x in range(475, 550):
    y = int(495 + 0.012*(x-512)**2)
    for dy in range(-5, 5):
        at = ((y+dy)*size+x)*4
        pixels[at:at+4] = bytes((54, 72, 48, 255))

def chunk(kind, value):
    return struct.pack('!I', len(value)) + kind + value + struct.pack('!I', zlib.crc32(kind + value) & 0xffffffff)
raw = b''.join(b'\0' + pixels[y*size*4:(y+1)*size*4] for y in range(size))
png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', size, size, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')
bundle = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('desktop/build/Cado.app')
resources = bundle / 'Contents' / 'Resources'
resources.mkdir(parents=True, exist_ok=True)
(resources / 'Cado.png').write_bytes(png)
