# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Whether the current request came with the token of a terminal, and what that rules out."""

from contextvars import ContextVar

from fastapi import HTTPException

# Set by AuthGate for every request
is_terminal_request: ContextVar[bool] = ContextVar("is_terminal_request", default=False)


def refuse_to_terminals(what: str) -> None:
    if is_terminal_request.get():
        raise HTTPException(403, f"The token of a terminal does not allow {what}.")
