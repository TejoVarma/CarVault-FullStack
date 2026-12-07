from uuid import UUID

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.car import Car
from app.models.host import Membership
from app.utils.auth_deps import get_current_user

# Outsiders get the same 404 whether the thing exists or not, so ids belonging
# to other hosts can't be probed. 403 is only for members whose role is too low.
def host_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Host account not found")


def car_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Car not found")


def find_membership(db: Session, host_id, user_id) -> Membership | None:
    return db.query(Membership).filter(Membership.host_id == host_id, Membership.user_id == user_id).first()


def check_role(membership: Membership, roles: tuple[str, ...]) -> None:
    if roles and membership.role not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires role: {' or '.join(roles)}",
        )


def require_membership(*roles: str):
    """Dependency for /host-accounts/{host_id}/... routes: the caller must belong to that host."""

    def dependency(
        host_id: UUID,
        current_user: dict = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Membership:
        membership = find_membership(db, host_id, current_user["id"])
        if membership is None:
            raise host_not_found()
        check_role(membership, roles)
        return membership

    return dependency


def car_for_member(*roles: str):
    """Dependency for /cars/{car_id} write routes: the caller must belong to the car's host."""

    def dependency(
        car_id: UUID,
        current_user: dict = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Car:
        car = db.query(Car).filter(Car.id == car_id).first()
        if car is None:
            raise car_not_found()
        membership = find_membership(db, car.host_id, current_user["id"])
        if membership is None:
            raise car_not_found()
        check_role(membership, roles)
        return car

    return dependency
