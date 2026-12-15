# app/schemas/base.py
from typing import Annotated

from flask import request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..errors import ApiError
from ..mailer import EmailError, normalise_email
from ..phones import PhoneError, normalise_phone


class Strict(BaseModel):
    """Every request body: unknown fields refused, no type coercion ("12" or 12.0 is not 12; audit M5)."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


Name = Annotated[str, StringConstraints(min_length=1, max_length=120)]
ShortText = Annotated[str, StringConstraints(max_length=500)]
Naira = Annotated[int, Field(ge=0, le=10_000_000_000)]  # whole naira, up to ₦10bn
Packs = Annotated[int, Field(ge=0, le=1_000_000)]


class HasPhone(Strict):
    phone: Annotated[str, StringConstraints(min_length=4, max_length=30)]

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        try:
            return normalise_phone(v)
        except PhoneError as e:
            raise ValueError(str(e)) from e


Email = Annotated[str, StringConstraints(min_length=3, max_length=254)]


def check_email(v: str | None) -> str | None:
    if v is None:
        return v
    try:
        return normalise_email(v)
    except EmailError as e:
        raise ValueError(str(e)) from e


class HasEmail(Strict):
    email: Email

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return check_email(v)


def parse[M: BaseModel](model: type[M]) -> M:
    raw = request.get_data(cache=True) or b"{}"
    if not request.is_json and raw != b"{}":
        raise ApiError(415, "VALIDATION", "Send JSON.")
    return model.model_validate_json(raw, strict=True)


class HasEmailOrPhone(Strict):
    """Sign-in bodies: the person types their email address OR their phone number (exactly one).
    A phone number is only used to find the account; the code still goes to the account's email."""

    email: Email | None = None
    phone: Annotated[str, StringConstraints(min_length=4, max_length=30)] | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        return check_email(v)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            return normalise_phone(v)
        except PhoneError as e:
            raise ValueError(str(e)) from e

    @model_validator(mode="after")
    def _one(self):
        if (self.email is None) == (self.phone is None):
            raise ValueError("Enter your email address or your phone number.")
        return self
