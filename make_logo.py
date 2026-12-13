# يعمل logo.png (512x512) و logo.ico لأداة حارس الكلام | يحتاج: pip install pillow
import math
from PIL import Image, ImageDraw, ImageFilter

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=(15, 20, 32, 255))
d.rounded_rectangle((18, 18, S - 19, S - 19), radius=215, outline=(34, 211, 238, 90), width=6)

CY, CYAN, AMBER, GRAY = S // 2, (34, 211, 238), (251, 191, 36), (90, 102, 128)

def burst(x0, n, peak, w=22, gap=14):
    xs = []
    for i in range(n):
        x = x0 + i * (w + gap)
        h = peak * (0.25 + 0.75 * math.sin(math.pi * (i + 0.5) / n) ** 1.2) * (0.8 + 0.2 * math.sin(i * 2.1))
        d.rounded_rectangle((x, CY - h, x + w, CY + h), radius=w // 2, fill=CYAN)
        xs.append(x)
    return xs[0], xs[-1] + w

def shield(x0, x1):             # مستطيل أصفر حوالين الكلام = هوامش الأمان
    d.rounded_rectangle((x0 - 30, CY - 330, x1 + 30, CY + 330), radius=40, outline=AMBER, width=8)

def dots(x0):
    for x in range(x0, x0 + 3 * 28, 28):
        d.ellipse((x, CY - 7, x + 14, CY + 7), fill=GRAY)

W = dict(w=18, gap=10)
a0, a1 = burst(135, 4, 140, **W); shield(a0, a1)
dots(a1 + 30 + 28)
b0, b1 = burst(a1 + 30 + 28 + 84 + 28 + 30, 7, 240, **W); shield(b0, b1)
dots(b1 + 30 + 28)
c0, c1 = burst(b1 + 30 + 28 + 84 + 28 + 30, 3, 125, **W); shield(c0, c1)
print("right edge:", c1 + 30, "of", S)

glow = img.filter(ImageFilter.GaussianBlur(10))
final = Image.alpha_composite(glow, img).resize((512, 512), Image.LANCZOS)
final.save("logo.png")
final.save("logo.ico", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
print("done")
