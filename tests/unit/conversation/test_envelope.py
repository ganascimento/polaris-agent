from polaris.tools.envelope import Error, Result, ResultCode


def test_result_ok():
    r = Result.from_ok({"x": 1})
    assert r.ok is True
    assert r.data == {"x": 1}
    assert r.error is None


def test_result_fail_with_retry_hint():
    r = Result.from_fail(ResultCode.invalid_args, "bad date", retry_hint="use YYYY-MM-DD")
    assert r.ok is False
    assert r.data is None
    assert isinstance(r.error, Error)
    assert r.error.code == ResultCode.invalid_args
    assert r.error.message == "bad date"
    assert r.error.retry_hint == "use YYYY-MM-DD"


def test_result_fail_without_retry_hint():
    r = Result.from_fail(ResultCode.not_found, "missing")
    assert r.error.retry_hint is None


def test_result_to_dict_shape_ok():
    payload = Result.from_ok({"x": 1}).to_dict()
    assert payload == {"ok": True, "data": {"x": 1}}


def test_result_to_dict_shape_fail():
    payload = Result.from_fail(ResultCode.invalid_args, "bad", retry_hint="hint").to_dict()
    assert payload == {
        "ok": False,
        "error": {"code": "invalid_args", "message": "bad", "retry_hint": "hint"},
    }


def test_result_to_dict_omits_retry_hint_when_absent():
    payload = Result.from_fail(ResultCode.internal, "boom").to_dict()
    assert payload == {"ok": False, "error": {"code": "internal", "message": "boom"}}


def test_result_to_dict_ok_with_no_data():
    payload = Result(ok=True, data=None).to_dict()
    assert payload == {"ok": True, "data": {}}


def test_result_code_has_five_values():
    values = {c.value for c in ResultCode}
    assert values == {
        "invalid_args",
        "not_found",
        "permission_denied",
        "internal",
        "external_dependency",
    }
