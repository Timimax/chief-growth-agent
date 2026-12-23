"""Exception types. Every failure the CLI can report maps to one of these."""


class CGAError(Exception):
    """Base class for all expected, user-facing errors."""


class ConfigError(CGAError):
    """Environment or settings are missing or invalid."""


class BrandError(ConfigError):
    """The brand profile is missing or invalid."""


class ProviderError(CGAError):
    """An external provider (model API, publishing API) failed."""


class UnknownPriceError(CGAError):
    """No price is on file for the requested model or option."""


class SpendError(CGAError):
    """Base class for anything that stops a paid step."""


class PaidStepBlocked(SpendError):
    """Paid work is not allowed in the current mode or without an opt-in."""


class StalePriceError(SpendError):
    """A price has not been confirmed against the billing console recently."""


class BudgetExceeded(SpendError):
    """The step would exceed a per-run, daily or monthly cap."""


class ConfirmationDeclined(SpendError):
    """Nobody confirmed the spend."""
