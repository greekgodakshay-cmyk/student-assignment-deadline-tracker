"""Security primitives: Argon2id password hashing with transparent legacy upgrade,
offline RFC email validation & domain policy, thread-safe rate limiting,
file-content/container validation, CSV formula neutralization, and response headers.
"""

from __future__ import annotations

import hashlib
import io
import re
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from typing import Any, Optional, Tuple
from urllib.parse import urlparse

from werkzeug.security import check_password_hash, generate_password_hash

try:
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerifyMismatchError

    _ARGON2 = PasswordHasher(
        time_cost=2,
        memory_cost=65536,  # 64 MiB — strong OWASP-recommended baseline
        parallelism=2,
        hash_len=32,
        salt_len=16,
    )
    ARGON2_AVAILABLE = True
except Exception:
    _ARGON2 = None
    ARGON2_AVAILABLE = False

try:
    from email_validator import EmailNotValidError, validate_email as _ev_validate_email

    EMAIL_VALIDATOR_AVAILABLE = True
except Exception:
    EmailNotValidError = ValueError  # type: ignore[assignment,misc]
    _ev_validate_email = None
    EMAIL_VALIDATOR_AVAILABLE = False

from config import BLOCKED_EMAIL_SUFFIXES

# Strict fallback regex if email-validator is unavailable
_FALLBACK_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)

# Macro-enabled or executable extensions explicitly rejected even inside containers
DISALLOWED_EXTENSIONS = frozenset(
    {
        "exe", "dll", "bat", "cmd", "sh", "ps1", "vbs", "js", "jar", "msi", "scr",
        "com", "pif", "php", "py", "rb", "pl", "hta", "reg", "lnk", "svg", "html",
        "htm", "docm", "xlsm", "pptm", "dotm", "xltm", "potm", "xlam", "ppam",
    }
)

# OOXML required archive entries for structural container validation
_OOXML_MARKERS = {
    "docx": ("word/document.xml", "[Content_Types].xml"),
    "pptx": ("ppt/presentation.xml", "[Content_Types].xml"),
    "xlsx": ("xl/workbook.xml", "[Content_Types].xml"),
}

_MACRO_MARKERS = (
    "vbaproject.bin",
    "macros/",
    "activex/",
)


# ---------------------------------------------------------------------------
# 1. Password Hashing & Transparent Upgrade-on-Login
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    """Hash a password using Argon2id (memory-hard), falling back to hardened scrypt."""
    if ARGON2_AVAILABLE and _ARGON2 is not None:
        return _ARGON2.hash(password)
    return generate_password_hash(password, method="scrypt:32768:8:1")


def verify_password(stored_hash: str, password: str) -> Tuple[bool, bool]:
    """Verify a password against Argon2id or legacy Werkzeug scrypt/pbkdf2 hashes.

    Returns (is_valid, needs_rehash). Never logs or returns plaintext passwords.
    """
    if not stored_hash or not password:
        return False, False

    if stored_hash.startswith("$argon2"):
        if not ARGON2_AVAILABLE or _ARGON2 is None:
            return False, False
        try:
            _ARGON2.verify(stored_hash, password)
            return True, _ARGON2.check_needs_rehash(stored_hash)
        except (VerifyMismatchError, InvalidHashError, ValueError):
            return False, False

    # Legacy Werkzeug hashes (e.g., scrypt, pbkdf2:sha256) preserved untouched
    try:
        valid = check_password_hash(stored_hash, password)
    except Exception:
        return False, False
    # Upgrade valid legacy hashes to Argon2id transparently on successful login
    return valid, bool(valid and ARGON2_AVAILABLE)


def check_password_strength(password: str) -> Tuple[bool, list[str], int]:
    """Evaluate password strength for new registrations (min 8 chars).

    Returns (meets_minimum, messages, score_0_to_4).
    """
    errors: list[str] = []
    if len(password) < 8:
        errors.append("Password must be at least 8 characters long.")
    if len(password) > 128:
        errors.append("Password must be at most 128 characters long.")

    score = 0
    if len(password) >= 8:
        score += 1
    if len(password) >= 12:
        score += 1
    if re.search(r"[a-z]", password) and re.search(r"[A-Z]", password):
        score += 1
    if re.search(r"\d", password) or re.search(r"[^A-Za-z0-9]", password):
        score += 1
    return len(errors) == 0, errors, min(score, 4)


def session_fingerprint(user_agent: str) -> str:
    """Create a short non-PII hash of the browser User-Agent for soft session binding."""
    ua = (user_agent or "").strip()[:300]
    return hashlib.sha256(ua.encode("utf-8", errors="ignore")).hexdigest()[:24]


# ---------------------------------------------------------------------------
# 2. Offline Email Validation & Domain Policy
# ---------------------------------------------------------------------------

def normalize_email(raw_email: str) -> str:
    """Trim whitespace and lowercase an email address consistently."""
    return (raw_email or "").strip().lower()


def is_blocked_email_domain(domain: str, blocked_suffixes: Tuple[str, ...] = BLOCKED_EMAIL_SUFFIXES) -> bool:
    """Check case-insensitively if a domain ends with a disallowed suffix.

    Matches exact suffix labels (e.g., '.in' blocks 'gmail.in' and 'college.ac.in'
    but NEVER blocks 'inside.com' or 'linkedin.com').
    """
    d = (domain or "").strip().lower().rstrip(".")
    for suffix in blocked_suffixes:
        suf = suffix.lower()
        bare = suf.lstrip(".")
        if d == bare or d.endswith(suf):
            return True
    return False


def validate_email_syntax_offline(raw_email: str) -> Tuple[bool, str, str]:
    """Validate email syntax strictly offline (no DNS/network calls).

    Returns (is_valid, normalized_email, error_message).
    """
    if raw_email is None:
        return False, "", "Email address is required."
    trimmed = raw_email.strip()
    if not trimmed:
        return False, "", "Email address is required."
    if any(ch.isspace() for ch in trimmed):
        return False, "", "Email address must not contain spaces or whitespace."
    if trimmed.count("@") != 1:
        return False, "", "Please enter a valid email address with a single '@' symbol."

    local, domain = trimmed.split("@", 1)
    if not local or not domain:
        return False, "", "Email address must include both a username and a domain."
    if ".." in local or ".." in domain:
        return False, "", "Email address cannot contain consecutive dots."
    if "." not in domain or domain.startswith(".") or domain.endswith("."):
        return False, "", "Please enter a complete domain name (e.g., student@gmail.com)."
    if len(trimmed) > 254:
        return False, "", "Email address is too long."

    if EMAIL_VALIDATOR_AVAILABLE and _ev_validate_email is not None:
        try:
            info = _ev_validate_email(trimmed, check_deliverability=False, allow_smtputf8=False)
            normalized = info.normalized.lower()
            return True, normalized, ""
        except EmailNotValidError as exc:
            return False, "", f"Invalid email address: {str(exc)}"
    else:
        if not _FALLBACK_EMAIL_RE.match(trimmed):
            return False, "", "Please enter a valid email address."
        return True, trimmed.lower(), ""


def validate_registration_email(
    raw_email: str,
    blocked_suffixes: Tuple[str, ...] = BLOCKED_EMAIL_SUFFIXES,
) -> Tuple[bool, str, str]:
    """Validate syntax AND enforce public student registration domain policy offline."""
    ok, normalized, err = validate_email_syntax_offline(raw_email)
    if not ok:
        return False, "", err
    domain = normalized.split("@", 1)[1]
    if is_blocked_email_domain(domain, blocked_suffixes=blocked_suffixes):
        return (
            False,
            normalized,
            "Registration is not allowed for .in, .gov, .gov.in, .ac.in, or .co.in email domains. "
            "Please use an email such as @gmail.com, @outlook.com, @yahoo.com, @university.edu, or @example.org.",
        )
    return True, normalized, ""


# ---------------------------------------------------------------------------
# 3. Thread-Safe Sliding-Window Rate Limiter (Traffic & Brute-Force Guard)
# ---------------------------------------------------------------------------

class SlidingWindowRateLimiter:
    """In-memory thread-safe sliding-window rate limiter suitable for multi-threaded Waitress."""

    def __init__(self, max_tracked_keys: int = 10000) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_keys = max_tracked_keys
        self._last_prune = time.monotonic()

    def allow(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """Check and record an event. Returns (allowed, retry_after_seconds)."""
        if limit <= 0 or window_seconds <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            # Periodic cleanup to bound memory under high traffic
            if len(self._buckets) > self._max_keys or (now - self._last_prune) > 300:
                stale_keys = [
                    k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff
                ]
                for k in stale_keys:
                    self._buckets.pop(k, None)
                self._last_prune = now

            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                return False, retry_after

            dq.append(now)
            return True, 0

    def reset(self, key_prefix: str = "") -> None:
        with self._lock:
            if not key_prefix:
                self._buckets.clear()
            else:
                for k in list(self._buckets.keys()):
                    if k.startswith(key_prefix):
                        self._buckets.pop(k, None)


# Shared application rate limiter instance
rate_limiter = SlidingWindowRateLimiter()


# ---------------------------------------------------------------------------
# 4. File Upload Content & Container Security Validation
# ---------------------------------------------------------------------------

def validate_document_upload(
    filename: str,
    file_bytes: bytes,
    allowed_extensions: frozenset[str],
    max_bytes: int,
) -> Tuple[bool, str, str]:
    """Validate uploaded academic document extension, magic bytes, container structure, and size.

    Returns (is_valid, ext, error_message). Rejects executables, macro-enabled docs,
    disguised unsupported files, and zip-bomb/path-traversal OOXML containers.
    """
    if not filename or "." not in filename:
        return False, "", "Please select a file with a valid extension."
    # Normalize Windows & POSIX separators so traversal attempts are stripped everywhere
    base_name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base_name or "." not in base_name or base_name in {".", ".."}:
        return False, "", "Please select a file with a valid filename and extension."

    ext = base_name.rsplit(".", 1)[1].lower()
    if ext in DISALLOWED_EXTENSIONS:
        return False, ext, f"File type '.{ext}' is prohibited for security reasons (no executables or macro-enabled files)."
    if ext not in allowed_extensions:
        allowed_list = ", ".join(sorted(e.upper() for e in allowed_extensions))
        return False, ext, f"Unsupported file format '.{ext}'. Allowed formats: {allowed_list}."

    size = len(file_bytes)
    if size == 0:
        return False, ext, "Uploaded file is empty."
    if size > max_bytes:
        mb = max_bytes // (1024 * 1024)
        return False, ext, f"File exceeds the maximum allowed size of {mb} MB."

    # Block common executable signatures regardless of extension
    if file_bytes[:2] == b"MZ" or file_bytes[:4] == b"\x7fELF" or file_bytes[:4] in {
        b"\xfe\xed\xfa\xce",
        b"\xfe\xed\xfa\xcf",
        b"\xce\xfa\xed\xfe",
        b"\xcf\xfa\xed\xfe",
    } or file_bytes[:2] == b"#!":
        return False, ext, "Executable content detected and rejected."

    if ext == "pdf":
        if not file_bytes.lstrip()[:5].startswith(b"%PDF-"):
            return False, ext, "Invalid PDF file signature. Please upload a genuine PDF document."
        # Block PDF local-command launch exploit actions (/Launch)
        if re.search(rb"/S\s*/Launch\b|/Launch\s*(/|<<|\()", file_bytes):
            return False, ext, "PDF contains prohibited /Launch action content and was rejected."
        return True, ext, ""

    if ext == "txt":
        if b"\x00" in file_bytes[:4096]:
            return False, ext, "File appears to be binary rather than plain text (.txt)."
        try:
            file_bytes[:8192].decode("utf-8")
        except UnicodeDecodeError:
            try:
                file_bytes[:8192].decode("latin-1")
            except UnicodeDecodeError:
                return False, ext, "Text file encoding is invalid."
        return True, ext, ""

    if ext in _OOXML_MARKERS:
        if not file_bytes[:4] == b"PK\x03\x04":
            return False, ext, f"Invalid .{ext.upper()} container. Please upload a genuine Office document."
        max_uncompressed = 100 * 1024 * 1024  # 100 MB decompression cap
        max_ratio = 200.0
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                names = zf.namelist()
                if len(names) > 2000:
                    return False, ext, "Archive contains too many internal entries."
                total_header_uncompressed = 0
                total_actual_uncompressed = 0
                lower_names = set()
                for info in zf.infolist():
                    norm_entry = info.filename.replace("\\", "/")
                    if norm_entry.startswith("/") or ".." in norm_entry.split("/"):
                        return False, ext, "Unsafe archive path detected inside document."
                    total_header_uncompressed += info.file_size
                    if total_header_uncompressed > max_uncompressed:
                        return False, ext, "Document expands beyond safe limits (possible zip bomb)."
                    if info.compress_size > 0 and (info.file_size / info.compress_size) > max_ratio and info.file_size > 1024 * 1024:
                        return False, ext, "Document compression ratio exceeds safe limits (possible zip bomb)."
                    # Stream-measure actual decompressed bytes to defeat spoofed zip headers
                    with zf.open(info, "r") as member:
                        while True:
                            chunk = member.read(65536)
                            if not chunk:
                                break
                            total_actual_uncompressed += len(chunk)
                            if total_actual_uncompressed > max_uncompressed:
                                return False, ext, "Document expands beyond safe limits (possible zip bomb)."
                    ln = norm_entry.lower()
                    lower_names.add(ln)
                    if any(marker in ln for marker in _MACRO_MARKERS):
                        return False, ext, "Macro-enabled or ActiveX Office documents are not permitted."

                required = _OOXML_MARKERS[ext]
                if not all(req.lower() in lower_names for req in required):
                    return False, ext, f"File does not appear to be a valid .{ext.upper()} document."
        except (zipfile.BadZipFile, RuntimeError):
            return False, ext, f"Corrupted .{ext.upper()} document."
        return True, ext, ""

    return True, ext, ""


def compute_sha256(data: bytes) -> str:
    """Compute SHA-256 hex digest of uploaded document bytes for integrity tracking."""
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 5. CSV Formula Injection, LIKE Escaping, Redirect & Filename Safety
# ---------------------------------------------------------------------------

def csv_safe_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection (CWE-1236) in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters so %, _ and \\ match literally."""
    return (value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def sanitize_download_filename(filename: Optional[str], fallback: str = "download") -> str:
    """Strip CR/LF, quotes, control chars, and path separators for Content-Disposition safety."""
    raw = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r'[\x00-\x1f\x7f"<>:|?*]+', "_", raw).strip(" .")
    return (cleaned[:160] or fallback)


def validate_internal_redirect(candidate: Optional[str], required_prefix: str = "/") -> Optional[str]:
    """Return candidate only if it is a safe relative internal path with the required prefix."""
    if not candidate:
        return None
    text = candidate.strip()
    if "\\" in text or "\r" in text or "\n" in text:
        return None
    parsed = urlparse(text)
    if parsed.scheme or parsed.netloc:
        return None
    if not text.startswith(required_prefix) or text.startswith("//"):
        return None
    return text


def ics_escape(value: Optional[str]) -> str:
    """Escape text values according to RFC 5545 iCalendar rules."""
    text = "" if value is None else str(value)
    text = text.replace("\\", "\\\\").replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")
    return text.replace(";", "\\;").replace(",", "\\,")


# ---------------------------------------------------------------------------
# 6. HTTP Security Response Headers
# ---------------------------------------------------------------------------

def apply_security_headers(response: Any, is_sensitive: bool = False) -> Any:
    """Attach hardened security headers suitable for offline local Flask apps."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    response.headers.setdefault(
        "Permissions-Policy",
        "geolocation=(), microphone=(), camera=(), payment=(), usb=()",
    )
    # Content Security Policy keeping everything strictly local/self
    csp = (
        "default-src 'self'; "
        "img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    response.headers.setdefault("Content-Security-Policy", csp)
    if is_sensitive:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
        response.headers["Pragma"] = "no-cache"
    return response
