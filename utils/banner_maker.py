import io
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

MAX_WELCOME_BANNER_BYTES = 8 * 1024 * 1024
MAX_WELCOME_BANNER_WIDTH = 1080
MAX_WELCOME_BANNER_HEIGHT = 576
WELCOME_BANNER_EXTENSIONS = {
    ".gif": "GIF",
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
}

def welcome_banner_guardrail_message(
    reason,
    size,
    width=None,
    height=None,
):
    dimensions = (
        f"{width}×{height} px"
        if width is not None and height is not None
        else "unknown dimensions"
    )
    size_mb = size / (1024 * 1024)
    return (
        f"❌ {reason} Actual image: {dimensions}, {size_mb:.2f} MB "
        f"({size:,} bytes). Allowed maximum: "
        f"{MAX_WELCOME_BANNER_WIDTH}×{MAX_WELCOME_BANNER_HEIGHT} px and "
        f"{MAX_WELCOME_BANNER_BYTES // (1024 * 1024)} MB; allowed formats: "
        ".gif, .png, .jpg, .jpeg."
    )

def inspect_uploaded_welcome_banner(filename, image_data):
    extension = Path(filename).suffix.lower()
    expected_format = WELCOME_BANNER_EXTENSIONS.get(extension)
    if expected_format is None:
        raise ValueError(
            f"Unsupported image extension {extension or '(none)'}. "
            "Allowed formats are .gif, .png, .jpg, and .jpeg."
        )

    try:
        with Image.open(io.BytesIO(image_data)) as image:
            width, height = image.size
            image_format = image.format
            image.verify()
    except (
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise ValueError("The uploaded file is not a valid image.") from error

    if image_format != expected_format:
        raise ValueError(
            f"The file contents do not match the {extension} extension."
        )
    return width, height

def load_member_card_font(size):
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = (
        windows_fonts / "arialbd.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path(
            "/usr/share/fonts/truetype/liberation2/"
            "LiberationSans-Bold.ttf"
        ),
    )
    for font_path in candidates:
        if font_path.is_file():
            try:
                return ImageFont.truetype(str(font_path), size)
            except OSError:
                continue
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except OSError:
        return ImageFont.load_default()

def draw_centered_member_text(draw, text, center_y, preferred_size):
    font_size = preferred_size
    while font_size >= 18:
        font = load_member_card_font(font_size)
        bounds = draw.textbbox((0, 0), text, font=font, stroke_width=3)
        if bounds[2] - bounds[0] <= 840:
            break
        font_size -= 2

    text_width = bounds[2] - bounds[0]
    text_height = bounds[3] - bounds[1]
    position = (
        (900 - text_width) / 2 - bounds[0],
        center_y - text_height / 2 - bounds[1],
    )
    draw.text(
        position,
        text,
        font=font,
        fill=(255, 255, 255, 255),
        stroke_width=3,
        stroke_fill=(0, 0, 0, 220),
    )

def build_member_card_overlay(
    avatar_bytes,
    display_name,
    member_count,
    is_welcome,
):
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    avatar_scale = 4
    avatar_size = 170
    border_size = 5
    avatar_high_res_size = avatar_size * avatar_scale
    avatar_border_high_res_size = (
        avatar_size + border_size * 2
    ) * avatar_scale
    with Image.open(io.BytesIO(avatar_bytes)) as source_avatar:
        avatar = ImageOps.fit(
            source_avatar.convert("RGBA"),
            (avatar_high_res_size, avatar_high_res_size),
            method=resampling,
        )

    avatar_mask = Image.new(
        "L",
        (avatar_high_res_size, avatar_high_res_size),
        0,
    )
    ImageDraw.Draw(avatar_mask).ellipse(
        (0, 0, avatar_high_res_size - 1, avatar_high_res_size - 1),
        fill=255,
    )
    avatar_with_border = Image.new(
        "RGBA",
        (avatar_border_high_res_size, avatar_border_high_res_size),
        (0, 0, 0, 0),
    )
    ImageDraw.Draw(avatar_with_border).ellipse(
        (
            0,
            0,
            avatar_border_high_res_size - 1,
            avatar_border_high_res_size - 1,
        ),
        fill=(255, 255, 255, 255),
    )
    border_offset = border_size * avatar_scale
    avatar_with_border.paste(
        avatar,
        (border_offset, border_offset),
        avatar_mask,
    )
    avatar_with_border = avatar_with_border.resize(
        (avatar_size + border_size * 2,) * 2,
        resampling,
    )
    overlay = Image.new("RGBA", (900, 450), (0, 0, 0, 0))
    overlay.alpha_composite(
        avatar_with_border,
        ((900 - avatar_with_border.width) // 2, 40),
    )

    if is_welcome:
        first_line = f"{display_name} just joined the server!"
        second_line = f"Member #{member_count}"
    else:
        first_line = f"{display_name} just left the server..."
        second_line = f"Members remaining: {member_count}"

    draw = ImageDraw.Draw(overlay)
    draw_centered_member_text(draw, first_line, 285, 42)
    draw_centered_member_text(draw, second_line, 350, 30)
    return overlay

def render_member_card(
    background,
    avatar_bytes,
    display_name,
    member_count,
    is_welcome,
):
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    card = ImageOps.fit(
        background.convert("RGBA"),
        (900, 450),
        method=resampling,
    )
    dark_overlay = Image.new("RGBA", (900, 450), (0, 0, 0, 115))
    card = Image.alpha_composite(card, dark_overlay)
    card.alpha_composite(
        build_member_card_overlay(
            avatar_bytes,
            display_name,
            member_count,
            is_welcome,
        )
    )

    output = io.BytesIO()
    card.save(output, format="PNG")
    output.seek(0)
    return output

def render_animated_member_card(
    gif_data,
    avatar_bytes,
    display_name,
    member_count,
    is_welcome,
):
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    dark_overlay = Image.new("RGBA", (900, 450), (0, 0, 0, 115))
    member_overlay = build_member_card_overlay(
        avatar_bytes,
        display_name,
        member_count,
        is_welcome,
    )
    frames = []
    durations = []
    with Image.open(io.BytesIO(gif_data)) as source:
        for frame in ImageSequence.Iterator(source):
            durations.append(frame.info.get("duration", 100))
            fitted_frame = ImageOps.fit(
                frame.convert("RGBA"),
                (900, 450),
                method=resampling,
            )
            background = Image.new(
                "RGBA",
                (900, 450),
                (43, 9, 9, 255),
            )
            background.alpha_composite(fitted_frame)
            card = Image.alpha_composite(background, dark_overlay)
            card.alpha_composite(member_overlay)
            frames.append(card.convert("RGB"))

    if not frames:
        raise ValueError("The configured welcome GIF contains no frames.")

    output = io.BytesIO()
    try:
        frames[0].save(
            output,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            disposal=2,
            optimize=False,
        )
    finally:
        for frame in frames:
            frame.close()
        member_overlay.close()
        dark_overlay.close()
    output.seek(0)
    return output

def get_member_card_filename(card, is_welcome):
    card.seek(0)
    try:
        with Image.open(card) as image:
            is_gif = image.format == "GIF"
    except (OSError, ValueError):
        is_gif = False
    finally:
        card.seek(0)

    if is_welcome:
        return "welcome.gif" if is_gif else "welcome_card.png"
    return "goodbye.gif" if is_gif else "goodbye_card.png"

