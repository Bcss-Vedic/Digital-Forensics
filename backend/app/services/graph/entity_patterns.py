"""Shared deterministic extractors for financial and forensic identifiers."""

import re

_COMMON_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "icloud.com",
        "protonmail.com",
        "live.com",
        "aol.com",
        "mail.com",
    }
)

# UPI handles typically look like user@okaxis, 9876543210@ybl, name@paytm (no dot in handle)
_UPI_RE = re.compile(r"\b([a-zA-Z0-9._-]{2,}@[a-zA-Z0-9]{2,20})\b")
_IFSC_RE = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_TXN_RE = re.compile(
    r"\b(?:UTR|TXN|TRN|REF|IMPS|NEFT|RTGS)\s*(?:NO\.?|ID|#|:|-)?\s*([A-Z0-9]{8,22})\b",
    re.IGNORECASE,
)
_BANK_ACCT_RE = re.compile(
    r"\b(?:A/C|ACCT|ACCOUNT)\s*(?:NO\.?|NUMBER|#|:)?\s*(\d{9,18})\b",
    re.IGNORECASE,
)


def extract_financial_identifiers(text: str | None) -> list[tuple[str, str]]:
    """Extract (entity_type, canonical_value) pairs for UPI, IFSC, TXN ref, and bank accounts."""
    if not text:
        return []
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for match in _UPI_RE.findall(text):
        val = match.lower()
        _, _, domain = val.partition("@")
        if domain in _COMMON_EMAIL_DOMAINS or "." in domain:
            continue
        item = ("upi_id", val)
        if item not in seen:
            seen.add(item)
            found.append(item)

    for match in _IFSC_RE.findall(text):
        item = ("ifsc_code", match.upper())
        if item not in seen:
            seen.add(item)
            found.append(item)

    for match in _TXN_RE.findall(text):
        item = ("txn_ref", match.upper())
        if item not in seen:
            seen.add(item)
            found.append(item)

    for match in _BANK_ACCT_RE.findall(text):
        item = ("bank_account", match)
        if item not in seen:
            seen.add(item)
            found.append(item)

    return found
