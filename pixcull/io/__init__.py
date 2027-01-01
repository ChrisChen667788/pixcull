from pixcull.io.exif import read_exif_time
from pixcull.io.formats import ALL_EXTS, IMG_EXTS, RAW_EXTS


def __getattr__(name):
    # Importing the extension list must not start LibRaw and NumPy.
    if name in ("list_images", "load_image"):
        from pixcull.io import loader

        return getattr(loader, name)
    raise AttributeError(name)


__all__ = ["ALL_EXTS", "IMG_EXTS", "RAW_EXTS", "list_images", "load_image", "read_exif_time"]
