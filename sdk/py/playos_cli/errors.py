# SPDX-License-Identifier: MIT
"""Shared CLI error type."""


class CliError(Exception):
    """A user-facing CLI failure with a stable code and exit status."""

    def __init__(self, message, *, code="error", exit_code=1, hint=None, extra=None):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.message = message
        self.hint = hint
        self.extra = extra or {}

    def to_dict(self):
        err = {"code": self.code, "message": self.message}
        if self.hint:
            err["hint"] = self.hint
        err.update(self.extra)
        return err
