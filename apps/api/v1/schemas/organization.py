"""Organization schemas."""

from typing import Optional, Dict, Any, List
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    description: Optional[str] = None
    logo_url: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    industry: Optional[str] = None
    size: Optional[str] = None
    country: Optional[str] = None
    region: Optional[str] = None
    timezone: Optional[str] = None
    plan: str = 'free'
    status: str = 'active'
    books_closed_through: Optional[date] = None
    direct_approval_limit: Optional[Decimal] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class OrganizationUpdate(BaseModel):
    """Fields that are left out keep their value."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default=None, min_length=2, max_length=255)
    email: Optional[EmailStr] = None
    direct_approval_limit: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=15, decimal_places=2,
        description="Payments, stock changes, orders and journal entries above it need a second person",
    )


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    slug: str
    description: Optional[str] = None
    icon: Optional[str] = None
    is_default: bool = False
    is_public: bool = False
    status: str = 'active'
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BusinessUnitResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    code: str
    description: Optional[str] = None
    currency: str = 'USD'
    country: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class TeamResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    business_unit_id: Optional[UUID] = None
    name: str
    slug: str
    description: Optional[str] = None
    team_type: Optional[str] = None
    avatar_url: Optional[str] = None
    is_default: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
