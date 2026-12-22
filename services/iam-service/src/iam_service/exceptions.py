"""Domain exceptions for IAM microservice."""

from __future__ import annotations


class IAMError(Exception):
    """Base IAM domain exception with HTTP status code mapping."""

    status_code: int = 400
    code: str = "IAM_ERROR"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(IAMError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(IAMError):
    status_code = 409
    code = "CONFLICT"


class AuthenticationError(IAMError):
    status_code = 401
    code = "AUTHENTICATION_FAILED"


class ForbiddenError(IAMError):
    status_code = 403
    code = "FORBIDDEN"


class CrossTenantAccessError(ForbiddenError):
    code = "CROSS_TENANT_FORBIDDEN"


class PrivilegeEscalationError(ForbiddenError):
    code = "PRIVILEGE_ESCALATION_DENIED"


class StaticSoDViolationError(ConflictError):
    status_code = 409
    code = "STATIC_SOD_VIOLATION"


class ContractorAccessDeniedError(ForbiddenError):
    code = "CONTRACTOR_ACCESS_DENIED"


class MFARequiredError(AuthenticationError):
    status_code = 403
    code = "MFA_REQUIRED"


class ValidationError(IAMError):
    status_code = 422
    code = "VALIDATION_ERROR"
