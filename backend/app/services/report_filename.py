"""File names for reports, from a pattern with placeholders (#201).

Used for downloads (pattern set on the report template) and for SharePoint
uploads (pattern set on the integration).
"""
import logging
import re
import unicodedata
from datetime import datetime, timezone
from string import Formatter
from urllib.parse import quote

logger = logging.getLogger(__name__)

DEFAULT_FILENAME_PATTERN = "{incident_ref} - {template_name}.pdf"
DEFAULT_TEMPLATE_NAME = "Incident Report"
PLACEHOLDERS = ("incident_ref", "incident_title", "template_name", "severity", "status", "date", "version")
MAX_PATTERN_LENGTH = 200

# Characters Windows, SharePoint and OneDrive reject in file names, and
# control characters, which must never reach a header.
_ILLEGAL_FILENAME_CHARS = re.compile(r'["*:<>?/\\|\x00-\x1f\x7f]')


def check_pattern(pattern: str) -> str | None:
    """What is wrong with a pattern, or None if it can be used."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        return f"Use at most {MAX_PATTERN_LENGTH} characters"
    try:
        fields = list(Formatter().parse(pattern))
    except ValueError:
        return "Check the braces: each placeholder looks like {incident_ref}"
    for _, name, spec, conversion in fields:
        if name is None:
            continue
        if name not in PLACEHOLDERS:
            return f"Unknown placeholder {{{name}}}. Use: " + " ".join(f"{{{p}}}" for p in PLACEHOLDERS)
        if spec or conversion:
            return f"Write the placeholder as {{{name}}}, without anything after it inside the braces"
    return None


def build_report_filename(pattern: str | None, **fields) -> str:
    """Render a pattern into a safe ``.pdf`` file name. A pattern that can't be
    used falls back to the default one."""
    values = {
        "incident_ref": "INC",
        "incident_title": "Incident",
        "template_name": DEFAULT_TEMPLATE_NAME,
        "severity": "",
        "status": "",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "version": "",
    }
    values.update({k: v for k, v in fields.items() if v is not None})
    values["incident_title"] = str(values["incident_title"])[:50]

    if pattern and check_pattern(pattern):
        logger.warning("Invalid report filename pattern %r; using the default", pattern)
        pattern = None
    name = (pattern or DEFAULT_FILENAME_PATTERN).format(**values)

    name = _ILLEGAL_FILENAME_CHARS.sub("-", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if name.lower().endswith(".pdf"):
        name = name[:-4].rstrip(" .")
    return f"{name[:200] or values['incident_ref']}.pdf"


def content_disposition(filename: str) -> str:
    """An ``attachment`` header that keeps accents and other letters in
    browsers that support it, with a plain ASCII name for the rest."""
    ascii_name = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r"\s+", " ", _ILLEGAL_FILENAME_CHARS.sub("-", ascii_name)).strip()
    if not re.sub(r"(?i)\.pdf$", "", ascii_name).strip(" .-"):
        ascii_name = "report.pdf"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
