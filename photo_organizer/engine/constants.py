"""Shared constants for the photo-organizer engine."""

PHOTO_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".tif",
    ".heic", ".heif", ".raw", ".cr2", ".nef", ".arw", ".dng",
    ".webp", ".mp4", ".mov", ".avi", ".mkv", ".3gp",
}

RAF_EXT = ".raf"

# Where RAF files are set aside by default: inside the chosen folder (same drive, so instant,
# and never emptied behind the user's back the way Windows %TEMP% is).
RAF_HOLD_DIR = "RAF_temp"

# Top-level folder names organize_pipeline never descends into (destinations + system).
SKIP_TOP = {"review", "fuji", ".claude"}

# Windows MAX_PATH classic limit; paths at/above this are flagged rather than attempted.
MAX_PATH_WINDOWS = 260

# Folders that belong to Windows / NAS software; never descended into or deleted.
SYSTEM_DIRS = {"$recycle.bin", "system volume information", "@eadir"}


def is_junk_file(name: str) -> bool:
    """macOS "AppleDouble" sidecars (._IMG_1.jpg) carry a photo extension but are not photos."""
    return name.startswith("._")
