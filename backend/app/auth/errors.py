"""Bledy autoryzacji niezalezne od HTTP; warstwa API zamienia je na kody odpowiedzi."""

from __future__ import annotations


class AuthError(Exception):
    """Wspolna klasa bledow uwierzytelniania i autoryzacji."""


class NotAuthenticatedError(AuthError):
    """Brak waznej sesji (401)."""


class AccessDeniedError(AuthError):
    """Zasob jest widoczny, ale rola lub status nie pozwala na operacje (403)."""


class ResourceNotFoundError(AuthError):
    """Zasob nie istnieje albo nalezy do kogos innego (404).

    Oba przypadki daja ten sam blad i ten sam komunikat, zeby po odpowiedzi nie dalo
    sie odgadnac, czy cudzy identyfikator istnieje.
    """


class InvalidCredentialsError(AuthError):
    """Zly login lub haslo (401) - bez wskazania, ktore z nich."""


class RateLimitedError(AuthError):
    """Przekroczony limit prob (429)."""

    def __init__(self, message: str, retry_after_s: int) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class CsrfError(AuthError):
    """Brak lub niezgodny token CSRF przy operacji zmieniajacej stan (403)."""
