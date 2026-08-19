"""Kokpit package. ``kokpit_version()`` is the one place code asks its own version."""
from importlib import metadata


def kokpit_version() -> str:
    """Installed package version, or ``'unknown'`` — never a guess, never an import of self."""
    try:
        return metadata.version("kokpit")
    except metadata.PackageNotFoundError:  # running from a checkout that was never installed
        return "unknown"
