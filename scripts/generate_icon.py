from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ICON_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
BG_COLOR = (25, 118, 210, 255)  # #1976d2
FG_COLOR = (255, 255, 255, 255)  # #ffffff
FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def generate_icon(output_path: Path) -> None:
    canvas_size = 512
    image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, 488, 488), radius=96, fill=BG_COLOR)

    font = _load_font(220)
    text = "PT"
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    pos_x = (canvas_size - text_w) / 2 - bbox[0]
    pos_y = (canvas_size - text_h) / 2 - bbox[1]
    draw.text((pos_x, pos_y), text, font=font, fill=FG_COLOR)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="ICO", sizes=ICON_SIZES)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    target = root / "assets" / "pca-torrent.ico"
    generate_icon(target)
    with Image.open(target) as ico:
        print(f"Generated {target} with sizes: {ico.info.get('sizes')}")
