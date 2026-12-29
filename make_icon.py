from PIL import Image, ImageDraw

img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
# speaker-ish rounded body with a bass-wave pulse ring, magenta accent
d.rounded_rectangle([24, 64, 148, 208], radius=24, fill=(40, 44, 60, 255))
d.ellipse([64, 120, 128, 184], outline=(255, 80, 160, 255), width=10)
d.ellipse([84, 140, 108, 164], fill=(255, 214, 120, 255))
for i, r in enumerate((150, 175, 200)):
    d.arc([120 - r // 3, 152 - r, 120 + r // 3, 152 + r], -60, 60,
          fill=(255, 80, 160, max(120, 255 - i * 60)), width=12)
    d.arc([130, 152 - r, 130 + r, 152 + r], -60, 60,
          fill=(255, 80, 160, max(120, 255 - i * 60)), width=12)
img.save("icon.ico", sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon.ico created")
