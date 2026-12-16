"""Native registration adaptation, imported only by separate-storage deployments."""

from uuid import UUID, uuid4

from langflow.services.database.models.user.model import UserCreate
from pydantic import ConfigDict, Field


class ProfileUserCreate(UserCreate):
    """Keep the native creation contract while preallocating its storage owner."""

    model_config = ConfigDict(hide_input_in_errors=True)

    id: UUID = Field(
        default_factory=uuid4,
        description="Broker-generated identity shared with its pre-provisioned default Folder.",
    )
    password: str = Field(
        exclude=True,
        repr=False,
        description="Validated profile PIN passed directly to native password hashing only.",
    )
