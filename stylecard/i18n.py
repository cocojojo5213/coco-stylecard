"""Request-local UI messages. The language of a generated card is set separately."""

from contextlib import contextmanager
from contextvars import ContextVar

_english = ContextVar("english_messages", default=False)


@contextmanager
def message_language(language: str):
    token = _english.set(language.lower().startswith("en"))
    try:
        yield
    finally:
        _english.reset(token)


def tr(zh: str, en: str) -> str:
    return en if _english.get() else zh
