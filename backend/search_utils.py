"""Keyword normalization, safety filtering, and typo-tolerant fuzzy search."""
import re
from typing import Iterable, List, Set, Tuple

# English & Bahasa Melayu offensive/profane terms excluded from Popular Searches
OFFENSIVE_WORDS: Set[str] = {
    "fuck", "fucking", "shit", "bitch", "asshole", "bastard", "dick", "cunt",
    "slut", "whore", "nigger", "faggot", "retard", "porn", "xxx", "nude", "nudes",
    "sex", "rape", "kill", "suicide", "terrorist",
    # Bahasa Melayu profanity / slurs
    "babi", "pukimak", "lancau", "pantat", "bodoh", "celaka", "sial", "kimak",
    "butoh", "konek", "pepek", "sundal", "haramjadah", "bangsat", "anjing",
    "keling", "pendatang",
}

# Patterns indicating personal / private info that must never appear in Popular Searches
EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
PHONE_OR_IC_RE = re.compile(r"\b\d{6}[- ]?\d{2}[- ]?\d{4}\b|\b(?:\+?60|0)\d[\d -]{7,12}\b|\d{7,}")
PERSONAL_NAME_MARKER_RE = re.compile(r"\b(bin|binti|bte|bt|a/l|a/p|s/o|d/o)\b", re.IGNORECASE)
SENSITIVE_PII_TERMS: Set[str] = {
    "mykad", "ic number", "no ic", "passport", "password", "credit card",
    "bank account", "phone number", "home address", "alamat rumah", "nombor telefon",
}

WORD_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def normalize_keyword(raw: str) -> str:
    """Normalize a search query for consistent storage and aggregation."""
    if not raw or not isinstance(raw, str):
        return ""
    cleaned = re.sub(r"\s+", " ", raw.strip().lower())
    return cleaned[:80]


def is_safe_search_keyword(keyword: str) -> bool:
    """Return False if keyword is offensive, personal-looking, or meaningless."""
    norm = normalize_keyword(keyword)
    if len(norm) < 2:
        return False
    if EMAIL_RE.search(norm) or URL_RE.search(norm) or PHONE_OR_IC_RE.search(norm):
        return False
    if PERSONAL_NAME_MARKER_RE.search(norm):
        return False
    for term in SENSITIVE_PII_TERMS:
        if term in norm:
            return False

    tokens = WORD_TOKEN_RE.findall(norm)
    if not tokens:
        return False
    # Reject pure numbers
    if all(t.isdigit() for t in tokens):
        return False
    # Reject offensive tokens or obvious obfuscations
    for tok in tokens:
        if tok in OFFENSIVE_WORDS:
            return False
        for bad in OFFENSIVE_WORDS:
            if len(bad) >= 4 and bad in tok:
                return False
    # Reject very long phrases likely pasted personal queries (> 5 words)
    if len(tokens) > 5:
        return False
    return True


def damerau_levenshtein(a: str, b: str, max_dist: int = 2) -> int:
    """Bounded Damerau-Levenshtein edit distance (handles transpositions & typos)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1

    prev2 = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        curr = [i] + [0] * lb
        row_min = curr[0]
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            val = min(
                prev[j] + 1,       # deletion
                curr[j - 1] + 1,   # insertion
                prev[j - 1] + cost,  # substitution
            )
            if (
                i > 1
                and j > 1
                and ca == b[j - 2]
                and a[i - 2] == b[j - 1]
                and prev2 is not None
            ):
                val = min(val, prev2[j - 2] + 1)  # transposition
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev2 = prev
        prev = curr
    return prev[lb]


def match_fields_fuzzy(query: str, fields: Iterable[str]) -> Tuple[bool, float, List[str]]:
    """
    Case-insensitive, partial-word and small-typo tolerant matcher.
    Returns (is_match, relevance_score, list_of_matched_words_for_highlighting).
    """
    norm_q = normalize_keyword(query)
    if not norm_q:
        return True, 0.0, []

    query_tokens = WORD_TOKEN_RE.findall(norm_q)
    if not query_tokens:
        return True, 0.0, []

    field_texts = [f.lower() for f in fields if f]
    joined = " ".join(field_texts)
    field_words = list(dict.fromkeys(WORD_TOKEN_RE.findall(joined)))

    matched_highlights: List[str] = []
    total_score = 0.0

    for qtok in query_tokens:
        token_matched = False
        best_token_score = 0.0

        # 1. Exact or partial substring match
        if qtok in joined:
            token_matched = True
            best_token_score = 3.0 if qtok in field_words else 2.2
            matched_highlights.append(qtok)
            for w in field_words:
                if qtok in w and w not in matched_highlights:
                    matched_highlights.append(w)

        # 2. Typo tolerance (for tokens >= 4 chars)
        if not token_matched and len(qtok) >= 4:
            max_edits = 1 if len(qtok) <= 6 else 2
            for w in field_words:
                if abs(len(w) - len(qtok)) <= max_edits:
                    dist = damerau_levenshtein(qtok, w, max_dist=max_edits)
                    if dist <= max_edits:
                        token_matched = True
                        score = 1.6 if dist == 1 else 1.1
                        if score > best_token_score:
                            best_token_score = score
                        if w not in matched_highlights:
                            matched_highlights.append(w)
                elif len(w) > len(qtok) and len(qtok) >= 5:
                    # Typo in prefix of a longer word (e.g. "footb" or "startap" vs "startups")
                    prefix = w[: len(qtok)]
                    dist = damerau_levenshtein(qtok, prefix, max_dist=1)
                    if dist <= 1:
                        token_matched = True
                        best_token_score = max(best_token_score, 1.3)
                        if w not in matched_highlights:
                            matched_highlights.append(w)

        if not token_matched:
            return False, 0.0, []
        total_score += best_token_score

    # Bonus if exact full query phrase appears
    if norm_q in joined:
        total_score += 2.0

    return True, total_score, matched_highlights[:20]
