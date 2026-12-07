import logging

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.car import Car
from app.models.host import HostAccount, Membership
from app.schemas.car import CarCreate, CarResponse
from app.schemas.host import MyHostAccount
from app.utils.auth_deps import get_current_user
from app.utils.host_deps import require_membership

router = APIRouter()
log = logging.getLogger("carvault.hosts")


@router.get("/mine", response_model=list[MyHostAccount])
def list_my_host_accounts(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Host accounts the caller belongs to, with their role in each."""
    rows = (
        db.query(HostAccount, Membership.role)
        .join(Membership, Membership.host_id == HostAccount.id)
        .filter(Membership.user_id == current_user["id"])
        .order_by(HostAccount.created_at, HostAccount.id)
        .all()
    )
    return [
        MyHostAccount(id=host.id, name=host.name, kind=host.kind, timezone=host.timezone, verified=host.verified, role=role)
        for host, role in rows
    ]


@router.post("/{host_id}/cars", response_model=CarResponse, status_code=status.HTTP_201_CREATED)
def create_car(
    car_data: CarCreate,
    membership: Membership = Depends(require_membership()),
    db: Session = Depends(get_db),
):
    """List a new car under this host account. Any member can."""
    # owner_id is still NOT NULL until the contract migration; it records who added the car.
    car = Car(host_id=membership.host_id, owner_id=membership.user_id, **car_data.model_dump())
    db.add(car)
    db.commit()
    db.refresh(car)
    log.info("car created car=%s host=%s", car.id, car.host_id)
    return CarResponse.model_validate(car)


@router.get("/{host_id}/cars", response_model=list[CarResponse])
def list_host_cars(membership: Membership = Depends(require_membership()), db: Session = Depends(get_db)):
    """All of this host's cars, including inactive ones."""
    cars = (
        db.query(Car)
        .filter(Car.host_id == membership.host_id)
        .order_by(Car.created_at.desc(), Car.id.desc())
        .all()
    )
    return [CarResponse.model_validate(car) for car in cars]
