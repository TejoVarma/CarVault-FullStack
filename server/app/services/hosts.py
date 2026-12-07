from typing import Optional

from sqlalchemy.orm import Session

from app.models.host import HostAccount, Membership
from app.models.user import User


def create_host_account(
    db: Session,
    owner: User,
    *,
    name: Optional[str] = None,
    kind: str = "individual",
    phone: Optional[str] = None,
    description: Optional[str] = None,
    pickup_instructions: Optional[str] = None,
) -> HostAccount:
    """Create a host account with `owner` as its first owner. The caller commits."""
    host = HostAccount(
        name=(name or "").strip() or f"{owner.first_name}'s Cars",
        kind=kind,
        phone=phone,
        description=description,
        pickup_instructions=pickup_instructions,
    )
    host.memberships.append(Membership(user_id=owner.id, role="owner"))
    db.add(host)
    return host
