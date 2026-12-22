"""Compatibility exports. The console and the command line use the same parameter store."""
from ..templates import (DEFAULTS, EXTRA, NAMES, RANGES, ROOT, SOURCES, RequestError, Templates,
                         copied, devices, keywords, launch_options, normalize, text)

__all__ = ("DEFAULTS", "EXTRA", "NAMES", "RANGES", "ROOT", "SOURCES", "RequestError", "Templates",
           "copied", "devices", "keywords", "launch_options", "normalize", "text")
