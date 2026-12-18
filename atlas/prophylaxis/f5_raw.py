"""Compatibility entry point for the stored F5-only export."""

from atlas.prophylaxis.raw_export import site_export


def f5_export(site):
    return site_export(site, f5_only=True)
