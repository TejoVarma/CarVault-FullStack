from uuid import UUID

from pydantic import BaseModel


class MyHostAccount(BaseModel):
    """A host account the caller belongs to, with their role in it."""

    id: UUID
    name: str
    kind: str
    timezone: str
    verified: bool
    role: str
