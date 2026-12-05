from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from app.schemas.common import InputModel, Name, OutputModel

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s.]{2,}$")


def _normalise_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not _EMAIL_RE.fullmatch(value):
        raise ValueError("Enter a valid email address")
    return value


Email = Annotated[str, AfterValidator(_normalise_email)]
# Upper bound protects the hasher from oversized inputs.
NewPassword = Annotated[str, StringConstraints(min_length=10, max_length=128)]


class RegisterRequest(InputModel):
    email: Email
    password: NewPassword = Field(json_schema_extra={"format": "password"})
    display_name: Name


class LoginRequest(InputModel):
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserOut(OutputModel):
    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime
