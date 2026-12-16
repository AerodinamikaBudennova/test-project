class GenerationError(Exception):
    """The provider failed to return a usable response."""


class GenerationTimeout(GenerationError):
    """The provider timed out."""


class TransientGenerationError(GenerationError):
    """The same provider request may succeed after a delay."""

    def __init__(self, reason: str, retry_after: float = 0):
        super().__init__(reason)
        self.retry_after = retry_after


class ConnectionTimeout(TransientGenerationError, GenerationTimeout):
    """The connection timed out before the request was delivered."""
