"""Hashowanie hasel (Argon2id) oraz zasady loginu i sily hasla."""

from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

#: Parametry domyslne argon2-cffi (RFC 9106, profil o niskim zuzyciu pamieci).
_hasher = PasswordHasher()
#: Skrot porownywany przy nieznanym loginie - czas odpowiedzi nie zdradza, czy konto istnieje.
_DUMMY_HASH = _hasher.hash("nieistniejace-konto-sbs")

LOGIN_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,31}$")
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128
PASSWORD_MIN_CLASSES = 3

#: Najczestsze hasla z publicznych wyciekow, ktore spelniaja reguly dlugosci i klas znakow.
COMMON_PASSWORDS = frozenset(
    {
        "password123!",
        "password1234",
        "qwerty12345!",
        "qwertyuiop1!",
        "zaq12wsxcde3",
        "1qaz2wsx3edc",
        "administrator1",
        "admin123456!",
        "haslo123456!",
        "polska12345!",
        "welcome12345",
        "iloveyou123!",
        "letmein12345",
        "passw0rd1234",
        "p@ssw0rd1234",
    }
)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Sprawdza haslo; przy braku konta wykonuje te sama prace na skrocie zastepczym."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def normalize_login(login: str) -> str:
    return login.strip().lower()


def login_problems(login: str) -> list[str]:
    if not LOGIN_PATTERN.fullmatch(normalize_login(login)):
        return ["Login: 3-32 znaki, male litery, cyfry oraz . _ - (na poczatku litera lub cyfra)"]
    return []


def password_problems(password: str, login: str = "") -> list[str]:
    """Lista niespelnionych wymagan; pusta lista oznacza haslo wystarczajaco silne."""
    problems: list[str] = []
    if len(password) < PASSWORD_MIN_LENGTH:
        problems.append(f"Haslo musi miec co najmniej {PASSWORD_MIN_LENGTH} znakow")
    if len(password) > PASSWORD_MAX_LENGTH:
        problems.append(f"Haslo moze miec najwyzej {PASSWORD_MAX_LENGTH} znakow")
    classes = sum(
        (
            any(char.islower() for char in password),
            any(char.isupper() for char in password),
            any(char.isdigit() for char in password),
            any(not char.isalnum() for char in password),
        )
    )
    if classes < PASSWORD_MIN_CLASSES:
        problems.append(
            "Haslo musi zawierac znaki z co najmniej 3 grup: male litery, wielkie litery,"
            " cyfry, znaki specjalne"
        )
    lowered = password.lower()
    normalized_login = normalize_login(login)
    if normalized_login and normalized_login in lowered:
        problems.append("Haslo nie moze zawierac loginu")
    if lowered in COMMON_PASSWORDS:
        problems.append("Haslo jest na liscie najczesciej uzywanych hasel")
    if len(set(password)) < 5:
        problems.append("Haslo musi zawierac co najmniej 5 roznych znakow")
    return problems
