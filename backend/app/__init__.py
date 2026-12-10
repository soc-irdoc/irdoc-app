import os
from pathlib import Path

# The repo's VERSION file, mounted here by docker-compose.yml. That compose file
# builds from source, so its images have no version baked in (#199).
VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def source_version() -> str:
    """The version of a source install, or "" when there is no VERSION file."""
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def resolve_version() -> str:
    """Baked into the image, else the mounted VERSION file, else the image tag."""
    return os.environ.get("APP_VERSION") or source_version() or os.environ.get("VERSION") or "dev"


# Same resolution as Settings.VERSION, without importing (and validating) the
# whole settings object - upgrade.sh prints this to confirm what is running.
__version__ = resolve_version()
