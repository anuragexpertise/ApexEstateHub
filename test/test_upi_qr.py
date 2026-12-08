import base64
import importlib.util
from pathlib import Path

import pytest

# Loaded by path, not `from app.services import upi_qr`: other tests in this suite replace `app` in sys.modules with a
# stub at import time, and this module has no dependency on the rest of the app.
_spec = importlib.util.spec_from_file_location(
    "upi_qr_under_test", Path(__file__).resolve().parents[1] / "app" / "services" / "upi_qr.py")
upi_qr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(upi_qr)


def test_a_handle_is_validated_like_the_database_does():
    assert upi_qr.is_valid_vpa("society@okbank")
    assert upi_qr.is_valid_vpa("apex.estate-1@ybl")
    for bad in (None, "", "no-at-sign", "a@b", "two@@banks", "with space@bank", "x" * 70 + "@bank", "name@"):
        assert not upi_qr.is_valid_vpa(bad)


def test_the_link_carries_the_payee_and_currency():
    uri = upi_qr.build_upi_uri("society@okbank", "Apex Estate RWA")
    assert uri == "upi://pay?pa=society@okbank&pn=Apex%20Estate%20RWA&cu=INR"


def test_amount_and_note_are_encoded_and_bounded():
    uri = upi_qr.build_upi_uri("society@okbank", "RWA", amount="1500.5", note="Maintenance C-112 & fine")
    assert "am=1500.50" in uri
    assert "tn=Maintenance%20C-112%20%26%20fine" in uri
    assert uri.count("&") == 4 and uri.endswith("%20fine")


@pytest.mark.parametrize("amount", [0, -1, "abc", "NaN", "Infinity"])
def test_a_bad_amount_is_refused(amount):
    with pytest.raises(ValueError):
        upi_qr.build_upi_uri("society@okbank", "RWA", amount=amount)


def test_a_malformed_handle_is_refused():
    with pytest.raises(ValueError):
        upi_qr.build_upi_uri("not a handle")


def test_a_qr_png_is_produced():
    uri = upi_qr.qr_png_data_uri(upi_qr.build_upi_uri("society@okbank", "RWA"))
    assert uri.startswith("data:image/png;base64,")
    assert base64.b64decode(uri.split(",", 1)[1])[:8] == b"\x89PNG\r\n\x1a\n"
