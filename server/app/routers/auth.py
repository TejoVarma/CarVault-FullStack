import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session
from datetime import datetime
from typing import Optional
import os
from dotenv import load_dotenv
from app.database import get_db
from app.models.user import User
from app.logs import mask_email, set_user
from app.services.hosts import create_host_account
from app.schemas.auth import (
    UserRegister,
    UserLogin,
    LoginResponse,
    UserResponse,
    BusinessProfileCreate,
)
from app.utils.security import PasswordHasher, JWTManager, create_user_token_data
from app.utils.auth_deps import (
    get_current_user,
    extract_token_from_header,
    ACCESS_TOKEN_COOKIE_NAME,
)

# Load environment variables
load_dotenv()

# Only send the cookie over HTTPS outside local development
COOKIE_SECURE = os.getenv("ENVIRONMENT", "development") != "development"

# Get token expiry from environment
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))

# Create router instance
router = APIRouter()
log = logging.getLogger("carvault.auth")


@router.post(
    "/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
def register_user(user_data: UserRegister, db: Session = Depends(get_db)):
    """
    Register a new user (customer or car owner)

    - **email**: Must be unique and valid format
    - **password**: Must meet security requirements (8+ chars, uppercase, lowercase, digit)
    - **first_name**: User's first name
    - **last_name**: User's last name
    - **phone**: Optional for customers, required for car owners
    - **initial_role**: "customer" (default) or "car_owner" — every account is
      always at least a customer; car_owner is an additional role on top
    """

    # Check if email already exists
    existing_user = db.query(User).filter(User.email == user_data.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    # Determine initial roles based on the chosen role at signup
    if user_data.initial_role == "car_owner":
        if not user_data.phone:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Phone number is required for car owner accounts",
            )
        initial_roles = ["customer", "car_owner"]
        date_became_car_owner = datetime.utcnow()
    else:
        initial_roles = ["customer"]
        date_became_car_owner = None

    # Hash password securely
    hashed_password = PasswordHasher.hash_password(user_data.password)

    # Create new user
    new_user = User(
        email=user_data.email,
        password_hash=hashed_password,
        first_name=user_data.first_name,
        last_name=user_data.last_name,
        phone=user_data.phone,
        roles=initial_roles,
        business_verified=False,
        date_became_car_owner=date_became_car_owner,
    )

    # Save to database
    db.add(new_user)
    host = None
    if user_data.initial_role == "car_owner":
        db.flush()  # assigns new_user.id, which the membership needs
        host = create_host_account(db, new_user, phone=user_data.phone)
    db.commit()
    db.refresh(new_user)

    log.info("user registered user=%s", new_user.id)
    if host is not None:
        log.info("host account created host=%s owner=%s", host.id, new_user.id)

    # Return user data (no sensitive information); model_validate picks up
    # is_customer/is_car_owner/business_name from the User model's properties
    return UserResponse.model_validate(new_user)


@router.post("/login", response_model=LoginResponse)
def login_user(credentials: UserLogin, response: Response, db: Session = Depends(get_db)):
    """
    Authenticate user and return JWT token

    - **email**: User's email address
    - **password**: User's password

    Returns access token valid for 24 hours with user information.
    Also sets it as an httpOnly cookie, for browser frontends — the token
    is still returned in the response body too, for API clients/testing
    tools that use the Authorization header instead.
    """

    # Find user by email
    user = db.query(User).filter(User.email == credentials.email).first()

    # Check if user exists and password is correct
    if not user or not PasswordHasher.verify_password(
        credentials.password, user.password_hash
    ):
        log.warning("login failed email=%s", mask_email(credentials.email))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Check if user is active
    if not user.is_active:
        log.warning("login refused, account inactive user=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user account"
        )

    # Create token data with user information
    token_data = create_user_token_data(user)

    # Generate JWT token (24 hours validity)
    access_token = JWTManager.create_access_token(token_data)

    # Update last login time
    user.last_login = datetime.utcnow()
    db.commit()
    set_user(user.id)
    log.info("login ok user=%s", user.id)

    response.set_cookie(
        key=ACCESS_TOKEN_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )

    # Return token and user info
    return LoginResponse(
        message="Login successful - valid for 24 hours",
        access_token=access_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,  # Convert minutes to seconds
        user=UserResponse.model_validate(user),
    )


@router.post("/logout")
def logout_user(response: Response):
    """
    Logout user: clears the auth cookie, and the client should also discard
    any token it's holding directly (e.g. from the response body at login).

    Note: JWTs are stateless — the token itself remains technically valid
    until it expires even after this call. This only removes where the
    browser automatically finds it; it doesn't invalidate the token itself.
    """
    response.delete_cookie(key=ACCESS_TOKEN_COOKIE_NAME)
    return {
        "message": "Logged out successfully",
        "detail": "Please remove token from client storage",
        "token_validity": "Token will expire automatically in 24 hours",
    }


@router.get("/verify-token")
def verify_token(token: Optional[str] = Depends(extract_token_from_header)):
    """
    Verify if the caller's token is valid (for testing purposes)

    Send the token the same way as any other protected route:
    `Authorization: Bearer <token>` header — not as a query parameter.
    """
    if not token:
        return {"valid": False, "message": "No token provided"}
    try:
        payload = JWTManager.verify_token(token)
        return {
            "valid": True,
            "user_id": payload.get("user_id"),
            "email": payload.get("email"),
            "roles": payload.get("roles"),
            "expires_at": datetime.fromtimestamp(payload.get("exp")),
            "issued_at": datetime.fromtimestamp(payload.get("iat")),
        }
    except HTTPException:
        return {"valid": False, "message": "Invalid or expired token"}


@router.post("/become-car-owner")
def become_car_owner(
    business_data: BusinessProfileCreate,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Upgrade the current (customer) account to also hold the car_owner role.

    - **business_name**, **business_phone**: required
    - **business_description**, **pickup_instructions**: optional
    """
    # Locking the row makes a double-submitted request wait for the first one,
    # then see the role it added, instead of creating a second host account.
    user = db.query(User).filter(User.id == current_user["id"]).with_for_update().first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if user.has_role("car_owner"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Already a car owner"
        )

    user.add_role("car_owner")
    user.business_profile = {
        "business_info": {
            "business_name": business_data.business_name,
            "business_description": business_data.business_description,
            "business_phone": business_data.business_phone,
        },
        "rental_policies": {
            "pickup_instructions": business_data.pickup_instructions,
        },
    }
    user.date_became_car_owner = datetime.utcnow()
    user.business_verified = False
    host = create_host_account(
        db,
        user,
        name=business_data.business_name,
        phone=business_data.business_phone,
        description=business_data.business_description,
        pickup_instructions=business_data.pickup_instructions,
    )

    db.commit()
    db.refresh(user)
    log.info("host account created host=%s owner=%s", host.id, user.id)

    return {
        "message": "Successfully upgraded to car owner",
        "roles": user.roles,
        "host_account": {"id": str(host.id), "name": host.name},
    }


@router.get("/me", response_model=UserResponse)
def get_current_user_info(
    current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get the current authenticated user's full profile, with role info."""
    # current_user (from the dependency) is a fast, partial view built from
    # the JWT + a minimal security-fields query — fetch the full row here
    # since this endpoint's whole purpose is returning the complete profile.
    user = db.query(User).filter(User.id == current_user["id"]).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return UserResponse.model_validate(user)
