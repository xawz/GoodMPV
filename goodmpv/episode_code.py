"""Shared explicit season/episode code recognition, independent of Qt/filesystem.

An S/E code can be attached directly to a release title or revision. Digit
bounds prevent truncating longer numbers; multiple independent codes and
multi-episode ranges are not single-file rename placeholders.
"""
from __future__ import annotations
import re

SEASON_EPISODE = re.compile(
    r"(?<![0-9])s([0-9]{1,2})[ ._-]?e([0-9]{1,3})(?:[-e]+(?!(?:480|576|720)p|(?:8|10)bit|4k)([0-9]{1,3}))?(?:v[0-9]{1,3})?(?![0-9]|[ve][0-9])",
    re.I | re.ASCII)
_RELEASE_PREFIX = re.compile(
    r"(?:2160p|1080p|720p|576p|480p|4k|uhd|bluray|blu[ ._-]?ray|bdrip|brrip|bdremux|web[ ._-]?dl|webrip|web|hdtv|"
    r"dvdrip|remux|hdr10\+?|hdr|dovi|dv|sdr|x26[45]|h\.?26[45]|hevc|avc|aac|flac|10bit|8bit|"
    r"proper|repack|internal|amzn|nf|hmax|dsnp|atvp|multi|dual[ ._-]?audio)", re.I | re.ASCII)


def release_only_prefix(prefix):
    """No actual show title before a code; separators/technical tags only."""
    text = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", prefix)
    text = text.strip(" ._-()")
    while text:
        token = _RELEASE_PREFIX.match(text)
        if not token:
            return False
        text = text[token.end():].strip(" ._-()")
    return True


def titleless_episode_code(stem):
    """One explicit episode number without a meaningful title prefix.

    Optional suffixes are episode/release details, not a title assertion.
    Reject multiple independent codes or a range instead of picking one.
    """
    matches = tuple(SEASON_EPISODE.finditer(stem))
    if len(matches) != 1:
        return None
    code = matches[0]
    if code.group(3) is not None or not release_only_prefix(stem[:code.start()]):
        return None
    return code
