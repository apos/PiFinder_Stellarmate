#!/usr/bin/env python3
"""Baut alle PiFinder x StellarMate Logo-Assets. Aufruf: python3 build_logo.py  (schreibt nach ./build_output, Quelle: ./source/tux_icon_300.png)
Schrift ist ein Platzhalter (TeX Gyre Heros Bold); Pfad FONT bei Bedarf anpassen."""
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
import numpy as np, matplotlib.colors as mc, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))

FONT = "/usr/share/texmf/fonts/opentype/public/tex-gyre/texgyreheros-bold.otf"  # Platzhalter, bis HeyApos-Schrift vorliegt
SIZE = 105
RED = (255, 60, 45, 255); RED_DEEP = (150, 35, 28, 255); ORANGE = (208, 80, 0, 255)  # ORANGE = StellarMate-Original #d05000
GAP_ICON_LINE, OFFSET_PF, GAP_LINE, LINE_EXTRA = 34, 40, 10, 40
os.makedirs("build_output", exist_ok=True)

# 1) Icon: Tux-Himmel Blau->Rot (Hue-Shift), kreisfoermig + roter Ring
im = Image.open("source/tux_icon_300.png").convert("RGB")
hsv = mc.rgb_to_hsv(np.array(im)/255.0); h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
m = (h > .45) & (h < .78); h[m] = .985; s[m] = np.clip(s[m]*1.3+.25, 0, 1)
icon = ImageEnhance.Contrast(Image.fromarray((mc.hsv_to_rgb(np.stack([h, s, v], -1))*255).astype("uint8"))).enhance(1.08)
sz = icon.size[0]; mask = Image.new("L", (sz, sz), 0); ImageDraw.Draw(mask).ellipse((0, 0, sz, sz), fill=255)
badge = Image.new("RGBA", (sz, sz), (0, 0, 0, 0)); badge.paste(icon, (0, 0), mask)
ring = Image.new("RGBA", (sz, sz), (0, 0, 0, 0)); ImageDraw.Draw(ring).ellipse((3, 3, sz-3, sz-3), outline=RED, width=6)
badge = Image.alpha_composite(badge, ring); badge.save("build_output/Logo-Icon.png")

# 2) Wortmarke: PiFinder auf Strich, StellarMate darunter; rechte Kante 'd' == rechte Kante 2. 'l'
font = ImageFont.truetype(FONT, SIZE); dt = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
def pos(t):
    xs, p = [], 0
    for i in range(1, len(t)+1):
        c = dt.textlength(t[:i], font=font); xs.append((p, c)); p = c
    return xs, p
pf, sm = "PiFinder", "StellarMate"
pfx, pfw = pos(pf); smx, smw = pos(sm)
d_end = pfx[pf.index("d")][1]; l2_end = smx[[i for i, c in enumerate(sm) if c == "l"][1]][1]
off_sm = OFFSET_PF + d_end - l2_end
cap_pf = -dt.textbbox((0, 0), pf, font=font, anchor="ls")[1]; cap_sm = -dt.textbbox((0, 0), sm, font=font, anchor="ls")[1]

def build(with_icon):
    ih = cap_pf + 2*GAP_LINE + cap_sm  # Icon-Hoehe == PiFinder-Oberkante bis StellarMate-Unterkante
    if with_icon:
        ic = badge.resize((int(sz*ih/sz), int(ih)), Image.LANCZOS); x0 = 10 + ic.width + GAP_ICON_LINE
    else: x0 = 10
    bw = max(OFFSET_PF+pfw, off_sm+smw) + LINE_EXTRA
    cv = Image.new("RGBA", (int(x0+bw+20), int(ih+40)), (0, 0, 0, 0)); d = ImageDraw.Draw(cv)
    ly = 20 + cap_pf + GAP_LINE
    if with_icon: cv.alpha_composite(ic, (10, int(ly-ic.height/2)))
    d.line((x0, ly, x0+bw, ly), fill=RED_DEEP, width=4); d.ellipse((x0-9, ly-9, x0+9, ly+9), fill=RED)
    d.text((x0+OFFSET_PF, ly-GAP_LINE), pf, font=font, fill=RED, anchor="ls")
    d.text((x0+off_sm, ly+GAP_LINE+cap_sm), sm, font=font, fill=ORANGE, anchor="ls")
    return cv.crop(cv.getbbox())
for name, wi in (("Text", False), ("Wortmarke", True)):
    img = build(wi)
    for var in ("Negativ_fuer-dunklen-hg", "Positiv_fuer-hellen-hg"): img.save(f"build_output/{name}_{var}.png")

print("OK")
