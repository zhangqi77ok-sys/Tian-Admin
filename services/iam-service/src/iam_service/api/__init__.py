"""FastAPI routers for iam-service."""

from iam_service.api.audit_router import router as audit_router
from iam_service.api.auth_router import router as auth_router
from iam_service.api.deny_rule_router import router as deny_rule_router
from iam_service.api.dict_router import router as dict_router
from iam_service.api.form_router import router as form_router
from iam_service.api.governance_router import router as governance_router
from iam_service.api.internal_router import router as internal_router
from iam_service.api.menu_router import router as menu_router
from iam_service.api.org_router import router as org_router
from iam_service.api.platform_router import router as platform_router
from iam_service.api.position_router import router as position_router
from iam_service.api.rbac_router import router as rbac_router
from iam_service.api.storage_router import router as storage_router
from iam_service.api.tenant_router import router as tenant_router
from iam_service.api.trace_router import router as trace_router
from iam_service.api.workflow_router import router as workflow_router

__all__ = [
    "audit_router",
    "auth_router",
    "deny_rule_router",
    "dict_router",
    "form_router",
    "governance_router",
    "internal_router",
    "menu_router",
    "org_router",
    "platform_router",
    "position_router",
    "rbac_router",
    "storage_router",
    "tenant_router",
    "trace_router",
    "workflow_router",
]
