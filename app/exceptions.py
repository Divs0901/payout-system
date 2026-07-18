class DomainError(Exception):
    """Base class for all business-rule violations. Mapped to HTTP 400 in routers."""


class NotFoundError(DomainError):
    """Mapped to HTTP 404 in routers."""


class AlreadyReconciledError(DomainError):
    pass


class InvalidSaleStatusError(DomainError):
    pass


class InsufficientBalanceError(DomainError):
    pass


class WithdrawalCooldownError(DomainError):
    pass


class InvalidWithdrawalStateError(DomainError):
    pass
