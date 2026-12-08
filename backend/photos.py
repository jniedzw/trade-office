"""Photos on jobs: checked, turned the right way up and made smaller when they're uploaded."""

from io import BytesIO

from PIL import Image, ImageOps

# A photo straight off a phone camera fits; anything bigger isn't a photo.
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
# A picture this big when opened is a trick to use up the server's memory.
MAX_PIXELS = 50_000_000
# Big enough to see the detail of a job on a phone, small enough to keep (about 150 KB each).
MAX_SIZE = (1600, 1600)
# The most photos one job can have.
MAX_PER_JOB = 12


def clean_photo(data):
    """Return an uploaded photo as a smaller JPEG, or None if it isn't a picture we can use.

    Saving it again as a fresh JPEG drops the hidden details phones add, like where it was taken.
    """
    if not data or len(data) > MAX_UPLOAD_BYTES:
        return None
    try:
        with Image.open(BytesIO(data)) as image:
            # Checked before load(), which is when the picture is actually unpacked.
            if image.width * image.height > MAX_PIXELS:
                return None
            image.load()
            # Phones often save photos sideways with a note saying which way is up: apply it.
            photo = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    photo.thumbnail(MAX_SIZE)
    out = BytesIO()
    photo.save(out, "JPEG", quality=75, optimize=True)
    return out.getvalue()
