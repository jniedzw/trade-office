"""Clients' logos: checked and resized when they're uploaded, then drawn on their PDFs."""

from io import BytesIO

from PIL import Image

# Bigger than any logo needs to be, so a phone photo of a van still uploads.
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
# A picture this big when opened is a trick to use up the server's memory, not a logo.
MAX_PIXELS = 25_000_000
# Logos are kept at most this size, which is sharp on a printed A4 page and keeps PDFs small.
MAX_SIZE = (800, 300)


def clean_logo(data):
    """Return an uploaded logo as a small PNG, or None if it isn't a picture we can use.

    Saving it again as a fresh PNG also drops anything hidden in the original file.
    """
    if not data or len(data) > MAX_UPLOAD_BYTES:
        return None
    try:
        with Image.open(BytesIO(data)) as image:
            # Checked before load(), which is when the picture is actually unpacked.
            if image.width * image.height > MAX_PIXELS:
                return None
            image.load()
            logo = image.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    logo.thumbnail(MAX_SIZE)
    out = BytesIO()
    logo.save(out, "PNG", optimize=True)
    return out.getvalue()
