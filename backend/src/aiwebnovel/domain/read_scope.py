"""P4-02: one consistent whole-book read per material selection.

A material selection (P1-04) asks for the same whole-book snapshots many times: the chapter
layout, every control record, every fact, every knowledge record, once per involved
character. On the million-character sample each of those reads costs a fraction of a
second and one preparation repeated them dozens of times (about 33 seconds in total).

Inside :func:`read_scope` the first read of each snapshot is kept for the rest of the
scope and every later read of the same key returns it. Nothing is cached outside a scope,
the scope belongs to one call stack (a ``ContextVar``), and a selection never writes, so
the answers are exactly the ones a fresh read would give, only taken once. Writes always
happen outside a scope; :func:`memo` refuses nothing, it only skips repeated reads.
"""

from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast

_SCOPE: ContextVar[dict[Hashable, Any] | None] = ContextVar("story_read_scope", default=None)


@contextmanager
def read_scope() -> Iterator[None]:
    """Keep whole-book snapshots for the duration of one read-only selection."""
    if _SCOPE.get() is not None:  # nested: the outer scope already holds the snapshots
        yield
        return
    token = _SCOPE.set({})
    try:
        yield
    finally:
        _SCOPE.reset(token)


def memo[T](key: Hashable, read: Callable[[], T]) -> T:
    """Return ``read()``; inside a scope, the first result for ``key`` is reused."""
    scope = _SCOPE.get()
    if scope is None:
        return read()
    if key not in scope:
        scope[key] = read()
    return cast(T, scope[key])
