from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, EmailStr, Field, StringConstraints

RoleName = Literal["owner", "admin", "engineer", "analyst", "viewer"]


def check_password(value: str) -> str:
    if not 10 <= len(value) <= 128:
        raise ValueError("Password must be 10 to 128 characters")
    if not any(c.isalpha() for c in value) or not any(c.isdigit() for c in value):
        raise ValueError("Password needs at least one letter and one digit")
    return value


Password = Annotated[str, Field(min_length=10, max_length=128), AfterValidator(check_password)]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class RegisterIn(BaseModel):
    email: Email
    password: Password
    full_name: Name
    organization_name: Name


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=128)


class ForgotIn(BaseModel):
    email: Email


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: Password


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: Password


class ProfileIn(BaseModel):
    full_name: Name


class OrganizationIn(BaseModel):
    name: Name


class InvitationIn(BaseModel):
    email: Email
    role: RoleName


class InvitationTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class InvitationAcceptIn(InvitationTokenIn):
    password: str = Field(max_length=128)
    full_name: Name | None = None  # required when the account does not exist yet


class InvitationPreview(BaseModel):
    organization_name: str
    email: str
    role: str
    account_exists: bool


class InvitationOut(BaseModel):
    id: UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class MemberUpdateIn(BaseModel):
    role: RoleName


class SwitchOrgIn(BaseModel):
    organization_id: UUID


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str


class OrganizationOut(BaseModel):
    id: UUID
    name: str
    slug: str
    role: str


class SessionOut(BaseModel):
    user: UserOut
    organization: OrganizationOut
    organizations: list[OrganizationOut]
    permissions: list[str]


class TokenOut(SessionOut):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: str
    joined_at: datetime


class AuditOut(BaseModel):
    id: UUID
    created_at: datetime
    action: str
    actor_email: str | None
    target_type: str | None
    target_id: str | None
    ip_address: str | None
    details: dict


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int
