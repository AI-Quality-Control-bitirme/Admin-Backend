"""Password recovery. Only the email recipient gets the raw token."""

import hashlib
import logging
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import Engine, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import hash_password
from app.models.user import User

LIFETIME = timedelta(minutes=15)
COOLDOWN = timedelta(minutes=1)
logger = logging.getLogger(__name__)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def send_link(settings: Settings, email: str, token: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Parolanı sıfırla"
    message["From"] = settings.smtp_from
    message["To"] = email
    url = f"{settings.panel_url.rstrip('/')}/#/reset-password?token={token}"
    message.set_content(
        f"Parolanı sıfırlamak için 15 dakika içinde bu bağlantıyı aç:\n\n{url}\n\n"
        "Bu isteği sen yapmadıysan e-postayı dikkate alma."
    )
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        if settings.smtp_starttls:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            if not settings.smtp_starttls:
                raise ValueError("SMTP credentials require STARTTLS")
            smtp.login(settings.smtp_username, settings.smtp_password or "")
        smtp.send_message(message)


def request_link(engine: Engine, email: str, settings: Settings) -> None:
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    with Session(engine) as db, db.begin():
        # Conditional update serializes concurrent requests without holding a lock during SMTP.
        issued = db.scalar(
            update(User)
            .where(
                User.email == email,
                User.is_active.is_(True),
                or_(User.reset_expires_at.is_(None), User.reset_expires_at <= now + LIFETIME - COOLDOWN),
            )
            .values(reset_digest=digest(token), reset_expires_at=now + LIFETIME)
            .returning(User.id)
        )
    if issued is None:
        return
    try:
        send_link(settings, email, token)
    except (OSError, ValueError, smtplib.SMTPException):
        logger.error("Password recovery email delivery failed")
        with Session(engine) as db, db.begin():
            db.execute(update(User).where(User.reset_digest == digest(token))
                       .values(reset_digest=None, reset_expires_at=None))


def consume_link(db: Session, token: str, password: str) -> bool:
    valid = (User.reset_digest == digest(token), User.is_active.is_(True))
    # Avoid bcrypt work on arbitrary invalid tokens. Recheck atomically after hashing.
    if db.scalar(select(User.id).where(*valid, User.reset_expires_at > datetime.now(timezone.utc))) is None:
        return False
    password_hash = hash_password(password)
    changed = db.scalar(
        update(User)
        .where(*valid, User.reset_expires_at > datetime.now(timezone.utc))
        .values(password_hash=password_hash, reset_digest=None, reset_expires_at=None,
                session_version=User.session_version + 1)
        .returning(User.id)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return changed is not None
