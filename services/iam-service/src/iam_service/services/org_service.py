"""Dual-tree Organization Service (Departments + EHS Safety Site Grids) and User Cert Management."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.token import blind_index_hmac, decrypt_field, encrypt_field

from iam_service.config import IAMSettings
from iam_service.exceptions import ConflictError, NotFoundError, ValidationError
from iam_service.models.org import Department, SiteGrid
from iam_service.models.rbac import Role, UserRole
from iam_service.models.system import Position, UserPosition
from iam_service.models.tenant import Tenant
from iam_service.models.user import RefreshSession, User, UserPermVersion, UserStatus
from iam_service.schemas.org import (
    DepartmentCreate,
    DepartmentUpdate,
    SiteGridCreate,
    SiteGridUpdate,
    UserCertUpdate,
    UserCreate,
    UserUpdate,
)
from iam_service.security import (
    ensure_utc,
    hash_password,
    sanitize_path_label,
    utc_now,
)
from iam_service.services.audit_service import AuditService
from iam_service.services.perm_version import bump_perm_versions
from iam_service.services.subtree import any_subtree_condition


def _parse_cert_expiry(raw: Any) -> datetime | None:
    """Parse a certification expiry value (datetime, date, or ISO-8601 string) to UTC."""
    if isinstance(raw, datetime):
        return ensure_utc(raw)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, 23, 59, 59, tzinfo=UTC)
    if isinstance(raw, str):
        text_val = raw.strip()
        if text_val.endswith("Z"):
            text_val = text_val[:-1] + "+00:00"
        try:
            return ensure_utc(datetime.fromisoformat(text_val))
        except ValueError:
            return None
    return None


def get_valid_abac_certs(
    abac_certs: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Filter ABAC safety certifications, excluding expired, revoked, or invalid entries."""
    if not abac_certs:
        return {}
    ref_time = ensure_utc(now) or utc_now()
    valid: dict[str, Any] = {}

    for cert_key, cert_val in abac_certs.items():
        if isinstance(cert_val, dict):
            if cert_val.get("valid") is False:
                continue
            if str(cert_val.get("status", "")).upper() in ("EXPIRED", "REVOKED"):
                continue
            expires_raw = cert_val.get("valid_until") or cert_val.get("expires_at")
            if expires_raw is not None:
                exp_utc = _parse_cert_expiry(expires_raw)
                if exp_utc is None or exp_utc <= ref_time:
                    continue
            valid[cert_key] = dict(cert_val)
        elif isinstance(cert_val, str):
            exp_utc = _parse_cert_expiry(cert_val)
            if exp_utc is not None:
                if exp_utc <= ref_time:
                    continue
                valid[cert_key] = {"expires_at": cert_val, "valid": True}
            else:
                valid[cert_key] = cert_val
        elif isinstance(cert_val, bool):
            if cert_val:
                valid[cert_key] = True
        elif cert_val is not None:
            valid[cert_key] = cert_val
    return valid


class OrgService:
    """Manages Departments, Physical Safety Site Grids, Users, and EHS Safety Qualifications."""

    def __init__(self, settings: IAMSettings, audit_service: AuditService) -> None:
        self.settings = settings
        self.audit = audit_service

    async def _get_tenant(self, session: AsyncSession, tenant_id: str) -> Tenant:
        res = await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        tenant = res.scalar_one_or_none()
        if tenant is None:
            raise NotFoundError(f"Tenant '{tenant_id}' not found.")
        return tenant

    # ---- Departments ----

    async def create_department(
        self,
        session: AsyncSession,
        payload: DepartmentCreate,
        *,
        actor_id: str = "system",
    ) -> Department:
        tenant = await self._get_tenant(session, payload.tenant_id)
        existing = await session.execute(
            select(Department).where(
                Department.tenant_id == tenant.id, Department.code == payload.code
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"Department code '{payload.code}' already exists in tenant.")

        label = sanitize_path_label(payload.code)
        if payload.parent_id:
            parent_res = await session.execute(
                select(Department).where(Department.id == payload.parent_id)
            )
            parent = parent_res.scalar_one_or_none()
            if parent is None:
                raise NotFoundError(f"Parent department '{payload.parent_id}' not found.")
            if parent.tenant_id != tenant.id:
                raise ValidationError("Parent department must belong to the same tenant.")
            dept_path = f"{parent.dept_path}.{label}"
            depth = parent.depth + 1
        else:
            dept_path = label
            depth = 0

        dept = Department(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            code=payload.code,
            name=payload.name,
            parent_id=payload.parent_id,
            dept_path=dept_path,
            depth=depth,
        )
        session.add(dept)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="org.department.create",
            resource_type="department",
            resource_id=dept.id,
            after_snapshot={"code": dept.code, "dept_path": dept.dept_path},
        )
        return dept

    async def get_department(self, session: AsyncSession, dept_id: str) -> Department:
        """按 id 取部门，不存在则抛 NotFoundError（供路由层做跨集团守卫）。"""
        dept = (
            await session.execute(select(Department).where(Department.id == dept_id))
        ).scalar_one_or_none()
        if dept is None:
            raise NotFoundError(f"Department '{dept_id}' not found.")
        return dept

    async def list_departments(self, session: AsyncSession, tenant_id: str) -> list[Department]:
        res = await session.execute(
            select(Department)
            .where(Department.tenant_id == tenant_id)
            .order_by(Department.depth.asc(), Department.dept_path.asc())
        )
        return list(res.scalars().all())

    async def resolve_department_subtree(
        self,
        session: AsyncSession,
        tenant_id: str,
        seed_dept_ids: list[str],
    ) -> list[str]:
        """把种子部门展开为其全部子孙部门 id，路径谓词下推 SQL 只返回子树行。"""
        cleaned_seeds = [d for d in seed_dept_ids if d]
        if not cleaned_seeds:
            return []

        seed_paths = list(
            (
                await session.execute(
                    select(Department.dept_path).where(
                        Department.tenant_id == tenant_id,
                        Department.id.in_(cleaned_seeds),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not seed_paths:
            return sorted(set(cleaned_seeds))

        subtree_ids = (
            await session.execute(
                select(Department.id).where(
                    Department.tenant_id == tenant_id,
                    any_subtree_condition(Department.dept_path, seed_paths),
                )
            )
        ).scalars().all()
        return sorted(set(cleaned_seeds) | set(subtree_ids))

    async def update_department(
        self,
        session: AsyncSession,
        dept_id: str,
        payload: DepartmentUpdate,
        *,
        actor_id: str = "system",
    ) -> Department:
        dept = (
            await session.execute(select(Department).where(Department.id == dept_id))
        ).scalar_one_or_none()
        if dept is None:
            raise NotFoundError(f"Department '{dept_id}' not found.")

        old_path = dept.dept_path
        recompute = False
        if payload.code is not None and payload.code.strip() != dept.code:
            new_code = payload.code.strip()
            dup = (
                await session.execute(
                    select(Department).where(
                        Department.tenant_id == dept.tenant_id,
                        Department.code == new_code,
                        Department.id != dept.id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise ConflictError(f"Department code '{new_code}' already exists in tenant.")
            dept.code = new_code
            recompute = True

        if payload.parent_id is not None and payload.parent_id != dept.parent_id:
            if payload.parent_id == dept.id:
                raise ValidationError("Department cannot be its own parent.")
            dept.parent_id = payload.parent_id or None
            recompute = True

        if payload.name is not None:
            dept.name = payload.name.strip()
        if payload.status is not None:
            dept.status = payload.status

        if recompute:
            label = sanitize_path_label(dept.code)
            if dept.parent_id:
                parent = (
                    await session.execute(
                        select(Department).where(Department.id == dept.parent_id)
                    )
                ).scalar_one_or_none()
                if parent is None:
                    raise NotFoundError(f"Parent department '{dept.parent_id}' not found.")
                if parent.tenant_id != dept.tenant_id:
                    raise ValidationError("Parent department must belong to the same tenant.")
                new_path = f"{parent.dept_path}.{label}"
                new_depth = parent.depth + 1
            else:
                new_path = label
                new_depth = 0
            depth_delta = new_depth - dept.depth
            dept.dept_path = new_path
            dept.depth = new_depth
            all_depts = await self.list_departments(session, dept.tenant_id)
            prefix = f"{old_path}."
            for child in all_depts:
                if child.id != dept.id and child.dept_path.startswith(prefix):
                    child.dept_path = new_path + child.dept_path[len(old_path) :]
                    child.depth += depth_delta

        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=dept.tenant_id,
            root_tenant_id=dept.root_tenant_id,
            actor_id=actor_id,
            action="org.department.update",
            resource_type="department",
            resource_id=dept.id,
            after_snapshot={"code": dept.code, "name": dept.name, "dept_path": dept.dept_path},
        )
        return dept

    async def delete_department(
        self,
        session: AsyncSession,
        dept_id: str,
        *,
        actor_id: str = "system",
    ) -> None:
        dept = (
            await session.execute(select(Department).where(Department.id == dept_id))
        ).scalar_one_or_none()
        if dept is None:
            raise NotFoundError(f"Department '{dept_id}' not found.")
        child = (
            await session.execute(
                select(Department.id).where(Department.parent_id == dept.id).limit(1)
            )
        ).scalar_one_or_none()
        if child is not None:
            raise ValidationError(
                "Cannot delete department with child departments.",
                status_code=400,
            )
        tenant_id, root_id, code = dept.tenant_id, dept.root_tenant_id, dept.code
        await session.delete(dept)
        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=tenant_id,
            root_tenant_id=root_id,
            actor_id=actor_id,
            action="org.department.delete",
            resource_type="department",
            resource_id=dept_id,
            before_snapshot={"code": code},
        )

    # ---- Safety Site Grids ----

    async def create_site_grid(
        self,
        session: AsyncSession,
        payload: SiteGridCreate,
        *,
        actor_id: str = "system",
    ) -> SiteGrid:
        tenant = await self._get_tenant(session, payload.tenant_id)
        existing = await session.execute(
            select(SiteGrid).where(
                SiteGrid.tenant_id == tenant.id, SiteGrid.code == payload.code
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"SiteGrid code '{payload.code}' already exists in tenant.")

        label = sanitize_path_label(payload.code)
        if payload.parent_id:
            parent_res = await session.execute(
                select(SiteGrid).where(SiteGrid.id == payload.parent_id)
            )
            parent = parent_res.scalar_one_or_none()
            if parent is None:
                raise NotFoundError(f"Parent site grid '{payload.parent_id}' not found.")
            if parent.tenant_id != tenant.id:
                raise ValidationError("Parent site grid must belong to the same tenant.")
            site_path = f"{parent.site_path}.{label}"
            depth = parent.depth + 1
        else:
            site_path = label
            depth = 0

        site = SiteGrid(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            code=payload.code,
            name=payload.name,
            parent_id=payload.parent_id,
            site_path=site_path,
            depth=depth,
            risk_grade=payload.risk_grade.value,
            geo_fence=payload.geo_fence,
        )
        session.add(site)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="org.site_grid.create",
            resource_type="site_grid",
            resource_id=site.id,
            after_snapshot={
                "code": site.code,
                "site_path": site.site_path,
                "risk_grade": site.risk_grade,
            },
        )
        return site

    async def get_site_grid(self, session: AsyncSession, grid_id: str) -> SiteGrid:
        """按 id 取安全网格，不存在则抛 NotFoundError（供路由层做跨集团守卫）。"""
        site = (
            await session.execute(select(SiteGrid).where(SiteGrid.id == grid_id))
        ).scalar_one_or_none()
        if site is None:
            raise NotFoundError(f"SiteGrid '{grid_id}' not found.")
        return site

    async def list_site_grids(self, session: AsyncSession, tenant_id: str) -> list[SiteGrid]:
        res = await session.execute(
            select(SiteGrid)
            .where(SiteGrid.tenant_id == tenant_id)
            .order_by(SiteGrid.depth.asc(), SiteGrid.site_path.asc())
        )
        return list(res.scalars().all())

    async def resolve_site_grid_subtree(
        self,
        session: AsyncSession,
        tenant_id: str,
        seed_site_ids: list[str],
    ) -> list[str]:
        """把种子安全网格展开为其全部子孙网格 id，路径谓词下推 SQL 只返回子树行。"""
        cleaned_seeds = [s for s in seed_site_ids if s]
        if not cleaned_seeds:
            return []

        seed_paths = list(
            (
                await session.execute(
                    select(SiteGrid.site_path).where(
                        SiteGrid.tenant_id == tenant_id,
                        SiteGrid.id.in_(cleaned_seeds),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not seed_paths:
            return sorted(set(cleaned_seeds))

        subtree_ids = (
            await session.execute(
                select(SiteGrid.id).where(
                    SiteGrid.tenant_id == tenant_id,
                    any_subtree_condition(SiteGrid.site_path, seed_paths),
                )
            )
        ).scalars().all()
        return sorted(set(cleaned_seeds) | set(subtree_ids))

    async def update_site_grid(
        self,
        session: AsyncSession,
        grid_id: str,
        payload: SiteGridUpdate,
        *,
        actor_id: str = "system",
    ) -> SiteGrid:
        site = (
            await session.execute(select(SiteGrid).where(SiteGrid.id == grid_id))
        ).scalar_one_or_none()
        if site is None:
            raise NotFoundError(f"SiteGrid '{grid_id}' not found.")

        old_path = site.site_path
        recompute = False
        if payload.code is not None and payload.code.strip() != site.code:
            new_code = payload.code.strip()
            dup = (
                await session.execute(
                    select(SiteGrid).where(
                        SiteGrid.tenant_id == site.tenant_id,
                        SiteGrid.code == new_code,
                        SiteGrid.id != site.id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise ConflictError(f"SiteGrid code '{new_code}' already exists in tenant.")
            site.code = new_code
            recompute = True

        if payload.parent_id is not None and payload.parent_id != site.parent_id:
            if payload.parent_id == site.id:
                raise ValidationError("SiteGrid cannot be its own parent.")
            site.parent_id = payload.parent_id or None
            recompute = True

        if payload.name is not None:
            site.name = payload.name.strip()
        if payload.risk_grade is not None:
            site.risk_grade = payload.risk_grade.value
        if payload.geo_fence is not None:
            site.geo_fence = payload.geo_fence
        if payload.status is not None:
            site.status = payload.status

        if recompute:
            label = sanitize_path_label(site.code)
            if site.parent_id:
                parent = (
                    await session.execute(
                        select(SiteGrid).where(SiteGrid.id == site.parent_id)
                    )
                ).scalar_one_or_none()
                if parent is None:
                    raise NotFoundError(f"Parent site grid '{site.parent_id}' not found.")
                if parent.tenant_id != site.tenant_id:
                    raise ValidationError("Parent site grid must belong to the same tenant.")
                new_path = f"{parent.site_path}.{label}"
                new_depth = parent.depth + 1
            else:
                new_path = label
                new_depth = 0
            depth_delta = new_depth - site.depth
            site.site_path = new_path
            site.depth = new_depth
            all_sites = await self.list_site_grids(session, site.tenant_id)
            prefix = f"{old_path}."
            for child in all_sites:
                if child.id != site.id and child.site_path.startswith(prefix):
                    child.site_path = new_path + child.site_path[len(old_path) :]
                    child.depth += depth_delta

        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=site.tenant_id,
            root_tenant_id=site.root_tenant_id,
            actor_id=actor_id,
            action="org.site_grid.update",
            resource_type="site_grid",
            resource_id=site.id,
            after_snapshot={
                "code": site.code,
                "name": site.name,
                "site_path": site.site_path,
                "risk_grade": site.risk_grade,
            },
        )
        return site

    async def delete_site_grid(
        self,
        session: AsyncSession,
        grid_id: str,
        *,
        actor_id: str = "system",
    ) -> None:
        site = (
            await session.execute(select(SiteGrid).where(SiteGrid.id == grid_id))
        ).scalar_one_or_none()
        if site is None:
            raise NotFoundError(f"SiteGrid '{grid_id}' not found.")
        child = (
            await session.execute(
                select(SiteGrid.id).where(SiteGrid.parent_id == site.id).limit(1)
            )
        ).scalar_one_or_none()
        if child is not None:
            raise ValidationError(
                "Cannot delete site grid with child site grids.",
                status_code=400,
            )
        tenant_id, root_id, code = site.tenant_id, site.root_tenant_id, site.code
        await session.delete(site)
        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=tenant_id,
            root_tenant_id=root_id,
            actor_id=actor_id,
            action="org.site_grid.delete",
            resource_type="site_grid",
            resource_id=grid_id,
            before_snapshot={"code": code},
        )

    # ---- Users & EHS Safety Qualification Certs ----

    async def create_user(
        self,
        session: AsyncSession,
        payload: UserCreate,
        *,
        actor_id: str = "system",
    ) -> User:
        tenant = await self._get_tenant(session, payload.tenant_id)
        existing = await session.execute(
            select(User).where(User.username == payload.username)
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(
                f"Username '{payload.username}' already exists globally."
            )

        if payload.dept_id:
            dept_res = await session.execute(
                select(Department).where(Department.id == payload.dept_id)
            )
            dept = dept_res.scalar_one_or_none()
            if dept is None or dept.tenant_id != tenant.id:
                raise ValidationError(
                    f"Department '{payload.dept_id}' does not belong to tenant '{tenant.id}'."
                )

        enc_key = self.settings.get_encryption_key_bytes()
        email_enc = encrypt_field(payload.email, enc_key) if payload.email else None
        email_hash = (
            blind_index_hmac(payload.email, self.settings.blind_index_secret)
            if payload.email
            else None
        )
        phone_enc = encrypt_field(payload.phone, enc_key) if payload.phone else None
        phone_hash = (
            blind_index_hmac(payload.phone, self.settings.blind_index_secret)
            if payload.phone
            else None
        )
        pw_hash = (
            hash_password(payload.password, iterations=self.settings.pbkdf2_iterations)
            if payload.password
            else None
        )

        user = User(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            dept_id=payload.dept_id,
            extra_dept_ids=list(payload.extra_dept_ids),
            site_ids=list(payload.site_ids),
            username=payload.username,
            display_name=payload.display_name,
            is_super_admin=payload.is_super_admin,
            email_enc=email_enc,
            email_hash=email_hash,
            phone_enc=phone_enc,
            phone_hash=phone_hash,
            password_hash=pw_hash,
            user_type=payload.user_type.value,
            contractor_valid_until=ensure_utc(payload.contractor_valid_until),
            safety_exam_passed=payload.safety_exam_passed,
            abac_certs=dict(payload.abac_certs),
            oidc_provider=payload.oidc_provider,
            oidc_sub=payload.oidc_sub,
            status=UserStatus.ACTIVE.value,
        )
        session.add(user)
        await session.flush()

        perm_ver = UserPermVersion(
            user_id=user.id,
            root_tenant_id=tenant.root_tenant_id,
            perm_version=1,
        )
        session.add(perm_ver)
        if payload.position_ids:
            pos_res = await session.execute(
                select(Position).where(Position.id.in_(payload.position_ids))
            )
            valid_pos = {p.id for p in pos_res.scalars().all()}
            for pid in dict.fromkeys(payload.position_ids):
                if pid in valid_pos:
                    session.add(UserPosition(user_id=user.id, position_id=pid))
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="org.user.create",
            resource_type="user",
            resource_id=user.id,
            after_snapshot={
                "username": user.username,
                "user_type": user.user_type,
                "dept_id": user.dept_id,
                "site_ids": user.site_ids,
            },
        )
        return user

    async def get_user(self, session: AsyncSession, user_id: str) -> User:
        res = await session.execute(select(User).where(User.id == user_id))
        user = res.scalar_one_or_none()
        if user is None:
            raise NotFoundError(f"User '{user_id}' not found.")
        return user

    async def list_users(
        self,
        session: AsyncSession,
        *,
        tenant_id: str | None = None,
        root_tenant_id: str | None = None,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> tuple[list[User], int]:
        """分页列用户并返回总数（业务数据集暴露无界全量问题后收口）。

        keyword 按用户名/显示名模糊匹配（AI 工具一直传此参数，此前被忽略）；
        总数走 COUNT 查询，调用方无需拉全量再数。
        """
        conditions = []
        if tenant_id:
            conditions.append(User.tenant_id == tenant_id)
        if root_tenant_id:
            conditions.append(User.root_tenant_id == root_tenant_id)
        if keyword:
            pattern = f"%{keyword}%"
            conditions.append(
                or_(User.username.ilike(pattern), User.display_name.ilike(pattern))
            )
        total = (
            await session.execute(
                select(func.count()).select_from(User).where(*conditions)
            )
        ).scalar_one()
        stmt = (
            select(User)
            .where(*conditions)
            .order_by(User.created_at.asc(), User.username.asc())
            .limit(limit)
            .offset(offset)
        )
        res = await session.execute(stmt)
        return list(res.scalars().all()), int(total)

    def decrypt_user_email(self, user: User) -> str | None:
        if not user.email_enc:
            return None
        return decrypt_field(user.email_enc, self.settings.get_encryption_key_bytes())

    def decrypt_user_phone(self, user: User) -> str | None:
        if not user.phone_enc:
            return None
        return decrypt_field(user.phone_enc, self.settings.get_encryption_key_bytes())

    async def update_user_certs(
        self,
        session: AsyncSession,
        user_id: str,
        payload: UserCertUpdate,
        *,
        actor_id: str = "system",
    ) -> User:
        """Update user's EHS safety qualification certs and bump perm_version."""
        user = await self.get_user(session, user_id)
        before_certs = dict(user.abac_certs or {})
        if payload.merge:
            merged = dict(before_certs)
            merged.update(payload.abac_certs)
            user.abac_certs = merged
        else:
            user.abac_certs = dict(payload.abac_certs)

        await bump_perm_versions(session, [user.id], user.root_tenant_id)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=actor_id,
            action="org.user.certs.update",
            resource_type="user",
            resource_id=user.id,
            before_snapshot={"abac_certs": before_certs},
            after_snapshot={"abac_certs": user.abac_certs},
        )
        return user

    async def update_user(
        self,
        session: AsyncSession,
        user_id: str,
        payload: UserUpdate,
        *,
        actor_id: str = "system",
    ) -> User:
        """Update user profile, org placement, type, status, super-admin flag, and optional positions."""
        user = await self.get_user(session, user_id)
        before = {
            "display_name": user.display_name,
            "tenant_id": user.tenant_id,
            "dept_id": user.dept_id,
            "user_type": user.user_type,
            "status": user.status,
            "is_super_admin": user.is_super_admin,
        }

        if payload.tenant_id is not None and payload.tenant_id != user.tenant_id:
            tenant = await self._get_tenant(session, payload.tenant_id)
            user.tenant_id = tenant.id
            user.root_tenant_id = tenant.root_tenant_id

        if payload.dept_id is not None:
            if payload.dept_id == "":
                user.dept_id = None
            else:
                dept_res = await session.execute(
                    select(Department).where(Department.id == payload.dept_id)
                )
                dept = dept_res.scalar_one_or_none()
                if dept is None:
                    raise ValidationError(f"Department '{payload.dept_id}' not found.")
                user.dept_id = dept.id

        if payload.display_name is not None:
            user.display_name = payload.display_name.strip()
        if payload.user_type is not None:
            user.user_type = payload.user_type.value
        if payload.status is not None:
            user.status = payload.status.value
        if payload.is_super_admin is not None:
            user.is_super_admin = payload.is_super_admin

        if payload.position_ids is not None:
            existing_pos = list(
                (
                    await session.execute(
                        select(UserPosition).where(UserPosition.user_id == user.id)
                    )
                )
                .scalars()
                .all()
            )
            for row in existing_pos:
                await session.delete(row)
            await session.flush()
            if payload.position_ids:
                pos_res = await session.execute(
                    select(Position).where(Position.id.in_(payload.position_ids))
                )
                valid_ids = {p.id for p in pos_res.scalars().all()}
                for pid in dict.fromkeys(payload.position_ids):
                    if pid in valid_ids:
                        session.add(UserPosition(user_id=user.id, position_id=pid))

        await bump_perm_versions(session, [user.id], user.root_tenant_id)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=actor_id,
            action="org.user.update",
            resource_type="user",
            resource_id=user.id,
            before_snapshot=before,
            after_snapshot={
                "display_name": user.display_name,
                "tenant_id": user.tenant_id,
                "dept_id": user.dept_id,
                "user_type": user.user_type,
                "status": user.status,
                "is_super_admin": user.is_super_admin,
            },
        )
        return user

    async def reset_user_password(
        self,
        session: AsyncSession,
        user_id: str,
        new_password: str,
        *,
        actor_id: str = "system",
    ) -> dict[str, Any]:
        """Admin password reset: update password hash, revoke sessions, bump perm_version, audit."""
        user = await self.get_user(session, user_id)
        user.password_hash = hash_password(
            new_password, iterations=self.settings.pbkdf2_iterations
        )
        now = utc_now()
        sess_res = await session.execute(
            select(RefreshSession).where(
                RefreshSession.user_id == user.id,
                RefreshSession.is_revoked.is_(False),
            )
        )
        active_sessions = list(sess_res.scalars().all())
        for rs in active_sessions:
            rs.is_revoked = True
            rs.revoked_at = now

        ver_res = await session.execute(
            select(UserPermVersion).where(
                UserPermVersion.user_id == user.id,
                UserPermVersion.root_tenant_id == user.root_tenant_id,
            )
        )
        ver_row = ver_res.scalar_one_or_none()
        if ver_row is None:
            ver_row = UserPermVersion(
                user_id=user.id,
                root_tenant_id=user.root_tenant_id,
                perm_version=2,
            )
            session.add(ver_row)
        else:
            ver_row.perm_version += 1

        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=actor_id,
            action="org.user.reset_password",
            resource_type="user",
            resource_id=user.id,
            after_snapshot={
                "revoked_sessions": len(active_sessions),
                "new_perm_version": ver_row.perm_version,
            },
        )
        return {
            "user_id": user.id,
            "revoked_sessions": len(active_sessions),
            "new_perm_version": ver_row.perm_version,
        }

    async def get_roles_for_users(
        self,
        session: AsyncSession,
        user_ids: list[str],
    ) -> dict[str, tuple[list[str], list[str]]]:
        """Batch-load `(role_ids, role_names)` keyed by `user_id`."""
        if not user_ids:
            return {}
        res = await session.execute(
            select(UserRole.user_id, Role.id, Role.name)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id.in_(user_ids))
            .order_by(Role.name.asc())
        )
        out: dict[str, tuple[list[str], list[str]]] = {}
        for uid, rid, rname in res.all():
            ids_list, names_list = out.setdefault(uid, ([], []))
            if rid not in ids_list:
                ids_list.append(rid)
                names_list.append(rname)
        return out
