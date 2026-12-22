"""Pydantic schemas for Tree Dictionaries, Menus, and Positions."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from iam_service.models.system import MenuType

# ---- Dictionaries ----


class DictTypeCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    is_tree: bool = False
    status: str = "ACTIVE"
    remark: str = ""


class DictTypeUpdate(BaseModel):
    name: str | None = None
    is_tree: bool | None = None
    status: str | None = None
    remark: str | None = None


class DictTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    name: str
    is_tree: bool
    status: str
    remark: str
    created_at: datetime
    updated_at: datetime


class DictItemCreate(BaseModel):
    dict_type_code: str = Field(..., min_length=1, max_length=64)
    parent_id: str | None = None
    label: str = Field(..., min_length=1, max_length=200)
    value: str = Field(..., min_length=1, max_length=128)
    sort_order: int = 0
    tag_color: str = "default"
    status: str = "ACTIVE"
    remark: str = ""


class DictItemUpdate(BaseModel):
    parent_id: str | None = None
    label: str | None = None
    value: str | None = None
    sort_order: int | None = None
    tag_color: str | None = None
    status: str | None = None
    remark: str | None = None


class DictItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    dict_type_code: str
    parent_id: str | None
    path: str
    label: str
    value: str
    sort_order: int
    tag_color: str
    status: str
    remark: str
    children: list[DictItemOut] = Field(default_factory=list)


class DictTranslateItemInput(BaseModel):
    type_code: str
    value: str


class DictTranslateRequest(BaseModel):
    items: list[DictTranslateItemInput] = Field(default_factory=list)


class DictTranslateItemOut(BaseModel):
    type_code: str
    value: str
    label: str
    tag_color: str = "default"


class DictTranslateResponse(BaseModel):
    items: list[DictTranslateItemOut] = Field(default_factory=list)


# ---- Menus ----


class MenuCreate(BaseModel):
    parent_id: str | None = None
    menu_type: MenuType = MenuType.MENU
    title: str = Field(..., min_length=1, max_length=128)
    route_key: str | None = None
    route_path: str | None = None
    icon: str | None = None
    perm_code: str | None = None
    sort_order: int = 0
    visible: bool = True
    status: str = "ACTIVE"


class MenuUpdate(BaseModel):
    parent_id: str | None = None
    menu_type: MenuType | None = None
    title: str | None = None
    route_key: str | None = None
    route_path: str | None = None
    icon: str | None = None
    perm_code: str | None = None
    sort_order: int | None = None
    visible: bool | None = None
    status: str | None = None


class MenuOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    parent_id: str | None
    menu_type: str
    title: str
    route_key: str | None
    route_path: str | None
    icon: str | None
    perm_code: str | None
    sort_order: int
    visible: bool
    status: str
    created_at: datetime
    children: list[MenuOut] = Field(default_factory=list)


# ---- Positions ----


class PositionCreate(BaseModel):
    tenant_id: str
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    sort_order: int = 0
    status: str = "ACTIVE"
    remark: str = ""


class PositionUpdate(BaseModel):
    name: str | None = None
    sort_order: int | None = None
    status: str | None = None
    remark: str | None = None


class PositionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    root_tenant_id: str
    code: str
    name: str
    sort_order: int
    status: str
    status_label: str = ""
    remark: str
    created_at: datetime
    updated_at: datetime


class UserPositionsUpdate(BaseModel):
    position_ids: list[str] = Field(default_factory=list)
