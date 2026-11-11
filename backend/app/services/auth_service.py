"""Konta i sesje: rejestracja, logowanie, wylogowanie, sesja goscia.

Mechanizm sesji: losowy, nieprzezroczysty token w ciasteczku ``HttpOnly`` +
``SameSite=Lax``. Serwer przechowuje tylko skrot SHA-256 tokenu - dla kont w tabeli
``user_sessions``, dla gosci w pamieci procesu. W odroznieniu od JWT sesje mozna
natychmiast uniewaznic (wylogowanie, usuniecie konta), a token nie jest dostepny
dla skryptow strony, wiec XSS nie moze go wykrasc.

Ciasteczko z ``SameSite=Lax`` nie jest wysylane przy zadaniach POST z obcych stron,
ale ochrona CSRF nie powinna zalezec tylko od przegladarki. Dlatego sesja ma
wlasny token CSRF (synchronizer token): strona dostaje go w odpowiedzi
``/api/auth/me`` i odsyla w naglowku ``X-CSRF-Token`` przy kazdej operacji
zmieniajacej stan. Obca strona nie moze go odczytac (CORS).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta

from app.auth.errors import InvalidCredentialsError, RateLimitedError
from app.auth.passwords import (
    hash_password,
    login_problems,
    needs_rehash,
    normalize_login,
    password_problems,
    verify_password,
)
from app.auth.principal import Principal, Role
from app.auth.rate_limit import SlidingWindowLimiter
from app.core.config import Settings
from app.services.guest_store import GuestStore
from app.storage.models import UserRole, now
from app.storage.repository import SessionRepository, UserRepository, UserView

GUEST_PREFIX = "g."
USER_PREFIX = "u."
#: Limit prob z jednego adresu IP jest luzniejszy niz na jeden login (wspolny NAT).
IP_LIMIT_FACTOR = 4


class RegistrationError(ValueError):
    """Login lub haslo nie spelnia wymagan."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class IssuedSession:
    token: str
    principal: Principal
    #: None - ciasteczko sesyjne (znika po zamknieciu przegladarki).
    max_age_s: int | None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_match(expected: str, provided: str | None) -> bool:
    return provided is not None and hmac.compare_digest(expected, provided)


class AuthService:
    def __init__(
        self,
        settings: Settings,
        users: UserRepository | None = None,
        sessions: SessionRepository | None = None,
        guests: GuestStore | None = None,
    ) -> None:
        self.settings = settings
        self.users = users or UserRepository()
        self.sessions = sessions or SessionRepository()
        self.guests = guests or GuestStore(
            idle_s=settings.guest_idle_minutes * 60,
            max_sessions=settings.guest_max_sessions,
            max_runs=settings.guest_max_runs,
            max_items=settings.guest_max_items,
        )
        self.login_limiter = SlidingWindowLimiter(
            settings.login_max_failures, settings.login_window_seconds
        )
        self.ip_limiter = SlidingWindowLimiter(
            settings.login_max_failures * IP_LIMIT_FACTOR, settings.login_window_seconds
        )
        self.signup_limiter = SlidingWindowLimiter(
            settings.signup_max_per_window, settings.signup_window_seconds
        )

    # ------------------------------------------------------------------
    # Konta
    # ------------------------------------------------------------------
    def register(self, login: str, password: str, client: str) -> IssuedSession:
        self._check_limit(self.signup_limiter, f"signup:{client}", "zakladania kont")
        normalized = normalize_login(login)
        problems = login_problems(normalized) + password_problems(password, normalized)
        if problems:
            raise RegistrationError(problems)
        self.signup_limiter.hit(f"signup:{client}")
        user = self.users.create(normalized, hash_password(password), UserRole.USER)
        return self._issue_user_session(user)

    def login(self, login: str, password: str, client: str) -> IssuedSession:
        normalized = normalize_login(login)
        login_key, ip_key = f"login:{normalized}", f"ip:{client}"
        self._check_limit(self.login_limiter, login_key, "logowania")
        self._check_limit(self.ip_limiter, ip_key, "logowania")

        user = self.users.by_login(normalized)
        if not verify_password(user.password_hash if user else None, password) or user is None:
            self.login_limiter.hit(login_key)
            self.ip_limiter.hit(ip_key)
            raise InvalidCredentialsError("Nieprawidlowy login lub haslo")

        self.login_limiter.reset(login_key)
        if needs_rehash(user.password_hash):
            self.users.set_password_hash(user.id, hash_password(password))
        return self._issue_user_session(user)

    def _issue_user_session(self, user: UserView) -> IssuedSession:
        token = USER_PREFIX + secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        ttl = timedelta(hours=self.settings.session_ttl_hours)
        self.sessions.create(_digest(token), user.id, csrf, now() + ttl)
        return IssuedSession(
            token=token,
            principal=self._user_principal(user, _digest(token), csrf),
            max_age_s=int(ttl.total_seconds()),
        )

    @staticmethod
    def _user_principal(user: UserView, session_id: str, csrf: str) -> Principal:
        role = Role.ADMIN if user.role == UserRole.ADMIN.value else Role.USER
        return Principal(
            role=role, session_id=session_id, csrf_token=csrf, user_id=user.id, login=user.login
        )

    # ------------------------------------------------------------------
    # Gosc
    # ------------------------------------------------------------------
    def start_guest(self, client: str) -> IssuedSession:
        """Anonimowa sesja bez konta - nic nie trafia do bazy."""
        key = f"guest:{client}"
        self._check_limit(self.signup_limiter, key, "sesji goscia")
        self.signup_limiter.hit(key)
        token = GUEST_PREFIX + secrets.token_urlsafe(32)
        session = self.guests.create(_digest(token), secrets.token_urlsafe(32))
        principal = Principal(
            role=Role.GUEST, session_id=session.id, csrf_token=session.csrf_token, guest=session
        )
        return IssuedSession(token=token, principal=principal, max_age_s=None)

    # ------------------------------------------------------------------
    # Sesje
    # ------------------------------------------------------------------
    def resolve(self, token: str | None) -> Principal | None:
        if not token:
            return None
        session_id = _digest(token)
        if token.startswith(GUEST_PREFIX):
            guest = self.guests.get(session_id)
            if guest is None:
                return None
            return Principal(
                role=Role.GUEST, session_id=session_id, csrf_token=guest.csrf_token, guest=guest
            )
        if not token.startswith(USER_PREFIX):
            return None
        resolved = self.sessions.resolve(session_id)
        if resolved is None:
            return None
        user, csrf = resolved
        return self._user_principal(user, session_id, csrf)

    def logout(self, principal: Principal) -> None:
        if principal.is_guest:
            self.guests.drop(principal.session_id)
        else:
            self.sessions.delete(principal.session_id)

    @staticmethod
    def _check_limit(limiter: SlidingWindowLimiter, key: str, what: str) -> None:
        retry_after = limiter.retry_after(key)
        if retry_after:
            raise RateLimitedError(
                f"Zbyt wiele prob {what}. Sprobuj ponownie za {retry_after} s.", retry_after
            )
