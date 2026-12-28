from __future__ import annotations

import re
import unicodedata

# Common CJK Compatibility / Kangxi Radical characters mapped to standard CJK ideographs.
_RADICAL_MAP = str.maketrans(
    {
        "\u2f00": "一",
        "\u2f08": "人",
        "\u2f1d": "力",
        "\u2f24": "口",
        "\u2f2f": "女",
        "\u2f3c": "工",
        "\u2f4a": "日",
        "\u2f4b": "曰",
        "\u2f4c": "月",
        "\u2f4d": "木",
        "\u2f54": "水",
        "\u2f55": "火",
        "\u2f6f": "目",
        "\u2f75": "竹",
        "\u2f8f": "言",
        "\u2f99": "贝",
        "\u2f9e": "车",
        "\u2fa6": "金",
        "\u2fa8": "门",
    }
)

_WHITESPACE_RE = re.compile(r"\s+")


def fold_radicals(text: str) -> str:
    """Fold Kangxi radicals and apply NFKC compatibility normalization."""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).translate(_RADICAL_MAP)


def normalize(text: str) -> str:
    """Normalize text for deterministic verbatim evidence matching."""
    if not text:
        return ""
    folded = fold_radicals(text).lower()
    # Normalize common Chinese/ASCII punctuation variations
    folded = (
        folded.replace("“", '"')
        .replace("”", '"')
        .replace("‘", "'")
        .replace("’", "'")
        .replace("—", "-")
        .replace("–", "-")
        .replace("：", ":")
        .replace("，", ",")
        .replace("。", ".")
        .replace("；", ";")
        .replace("（", "(")
        .replace("）", ")")
        .replace("【", "[")
        .replace("】", "]")
    )
    return _WHITESPACE_RE.sub(" ", folded).strip()


def evidence_variants(text: str) -> list[str]:
    """Split an evidence string on `||` into non-empty trimmed variants."""
    if not text:
        return []
    return [part.strip() for part in text.split("||") if part.strip()]


def missing_variants(text: str, normalized_corpus: str) -> list[str]:
    """Return variants from `text` (split by `||`) that do not appear in `normalized_corpus`.

    If `text` has multiple `||`-separated variants, matching ANY variant is considered satisfied
    (returns `[]`); if none match, returns all normalized-missing variants.
    """
    variants = evidence_variants(text)
    if not variants:
        return []
    missing: list[str] = []
    for variant in variants:
        if normalize(variant) in normalized_corpus:
            return []
        missing.append(variant)
    return missing
