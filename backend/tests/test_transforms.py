import pytest

from app.transforms.library import TransformError, TransformSpecError, apply, validate_spec


def t(name, value, **args):
    return apply({"name": name, "args": args}, value)


def test_parse_date_strict_with_suggestion():
    assert t("parse_date", "04/24/2022", formats=["%m/%d/%Y"]) == "2022-04-24T00:00:00Z"
    with pytest.raises(TransformError) as exc:
        t("parse_date", "23.04.2021", formats=["%m/%d/%Y"])
    assert exc.value.suggestion["value"] == "2021-04-23T00:00:00Z"
    assert exc.value.suggestion["add_format"] == "%d.%m.%Y"


def test_parse_epoch():
    assert t("parse_epoch", 1744934400, unit="s") == "2025-04-18T00:00:00Z"
    assert t("parse_epoch", "1744934400000", unit="ms") == "2025-04-18T00:00:00Z"


@pytest.mark.parametrize("value,args,expected", [
    ("16,407.22", {"unit": "major"}, 1640722),
    ("$1,204.50", {"unit": "major"}, 120450),
    ("1.204,50", {"unit": "major", "decimal_separator": ","}, 120450),
    (1250, {"unit": "minor"}, 1250),
    (12.5, {"unit": "major"}, 1250),
    ("-10.00", {"unit": "major"}, -1000),
])
def test_to_cents(value, args, expected):
    assert t("to_cents", value, **args) == expected


def test_to_cents_rejects_garbage_and_fractional_minor():
    with pytest.raises(TransformError):
        t("to_cents", "N/A", unit="major")
    with pytest.raises(TransformError):
        t("to_cents", "12.5", unit="minor")


def test_phone_country_currency_email():
    assert t("normalize_phone", "(481) 450-4657") == "+14814504657"
    assert t("normalize_phone", "+44 20 7946 0958") == "+442079460958"
    assert t("country_to_iso2", "Deutschland") == "DE"
    assert t("country_to_iso2", "u.s.") == "US"
    with pytest.raises(TransformError):
        t("country_to_iso2", "Narnia")
    with pytest.raises(TransformError) as exc:
        t("country_to_iso2", "Germny")
    assert exc.value.suggestion["value"] == "DE"
    assert t("currency_code", " usd ") == "USD"
    assert t("currency_code", "dollars") == "DOLLARS"  # never translated silently
    assert t("normalize_email", " Jane@Acme.COM ") == "jane@acme.com"


def test_map_enum():
    m = {"PAID": "paid", "Past Due": "overdue"}
    assert t("map_enum", "paid", mapping=m) == "paid"
    assert t("map_enum", "past due", mapping=m) == "overdue"
    with pytest.raises(TransformError):
        t("map_enum", "ASAP", mapping=m)


def test_nulls_pass_through():
    for name, args in [("trim", {}), ("parse_date", {"formats": ["iso"]}), ("to_cents", {"unit": "major"})]:
        assert apply({"name": name, "args": args}, "  ") is None


def test_whitelist_and_arg_validation():
    with pytest.raises(TransformSpecError):
        validate_spec({"name": "eval", "args": {}})
    with pytest.raises(TransformSpecError):
        validate_spec({"name": "to_cents", "args": {"unit": "dollars"}})
    with pytest.raises(TransformSpecError):
        validate_spec({"name": "trim", "args": {"unexpected": 1}})
