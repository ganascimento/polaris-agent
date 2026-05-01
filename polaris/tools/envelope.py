from dataclasses import dataclass
from enum import StrEnum


class ResultCode(StrEnum):
    invalid_args = "invalid_args"
    not_found = "not_found"
    permission_denied = "permission_denied"
    internal = "internal"
    external_dependency = "external_dependency"


@dataclass(frozen=True)
class Error:
    code: ResultCode
    message: str
    retry_hint: str | None = None


@dataclass(frozen=True)
class Result:
    ok: bool
    data: dict | None = None
    error: Error | None = None

    @classmethod
    def from_ok(cls, data: dict) -> "Result":
        return cls(ok=True, data=data)

    @classmethod
    def from_fail(cls, code: ResultCode, message: str, retry_hint: str | None = None) -> "Result":
        return cls(ok=False, error=Error(code=code, message=message, retry_hint=retry_hint))

    def to_dict(self) -> dict:
        if self.ok:
            return {"ok": True, "data": self.data or {}}
        assert self.error is not None
        error_dict: dict = {"code": self.error.code.value, "message": self.error.message}
        if self.error.retry_hint:
            error_dict["retry_hint"] = self.error.retry_hint
        return {"ok": False, "error": error_dict}
