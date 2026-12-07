import uuid

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, String, Text, UniqueConstraint, false
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base

HOST_KINDS = ("individual", "business")
MEMBER_ROLES = ("owner", "staff")


class HostAccount(Base):
    """The "shop" cars belong to: one person's account or a rental business."""

    __tablename__ = "host_accounts"
    __table_args__ = (CheckConstraint("kind IN ('individual', 'business')", name="ck_host_accounts_kind"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False, default="individual")
    phone = Column(String(20), nullable=True)
    description = Column(Text, nullable=True)
    pickup_instructions = Column(Text, nullable=True)
    timezone = Column(String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata")
    verified = Column(Boolean, nullable=False, default=False, server_default=false())
    # Whatever was in users.business_profile when it was migrated, kept so nothing is lost.
    legacy_profile = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    memberships = relationship("Membership", back_populates="host", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<HostAccount(id={self.id}, name={self.name!r}, kind={self.kind})>"


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("host_id", "user_id", name="uq_memberships_host_user"),
        CheckConstraint("role IN ('owner', 'staff')", name="ck_memberships_role"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    host_id = Column(UUID(as_uuid=True), ForeignKey("host_accounts.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    role = Column(String(10), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    host = relationship("HostAccount", back_populates="memberships")

    def __repr__(self):
        return f"<Membership(host_id={self.host_id}, user_id={self.user_id}, role={self.role})>"
