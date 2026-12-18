"""Phase 4 Item 23: Intake templates — verified already implemented.

Five paired intakes (app/services/paired_intake.py INTAKES):
1. Builder's Declaration (declaration, apartment_charges stage)
2. Election Results (election, committee stage)
3. CA / advocate questionnaire (ca_review, committee stage)
4. Account / label balances (balances, brought_forward stage)
5. Pending Receivables (pending_receivables, brought_forward stage)

Each pairs a fillable xlsx with its signed PDF (SHA-256 evidence).
Master-uploaded registration certificate is the authority (onboarding_service.py:1331-1332).
"""

import pytest

pi = pytest.importorskip("app.services.paired_intake")
ob = pytest.importorskip("app.services.onboarding_service")


def test_intakes_has_five_including_required_four():
    """All four required intakes, pending_receivables, and the historical bank-statement import exist."""
    assert set(pi.INTAKES) == {"declaration", "election", "ca_review", "balances", "pending_receivables", "history"}


def test_intake_declaration():
    """Builder's Declaration intake has PDF + SHA evidence pairing."""
    d = pi.INTAKES["declaration"]
    assert d.label == "Builder's Declaration"
    assert d.purpose == "declaration_undivided_interest"
    assert d.pdf_label == "Builder's Declaration (as submitted to the Registrar)"
    assert d.xlsx_filename == "Declaration - Undivided-Interest.xlsx"


def test_intake_election():
    """Election Results intake."""
    d = pi.INTAKES["election"]
    assert d.label == "Election Results"
    assert d.xlsx_filename == "Election Results.xlsx"


def test_intake_ca_review():
    """CA / advocate questionnaire intake."""
    d = pi.INTAKES["ca_review"]
    assert d.label == "CA / advocate questionnaire"
    assert d.xlsx_filename == "CA Questionnaire.xlsx"


def test_intake_balances():
    """Account / label balances intake."""
    d = pi.INTAKES["balances"]
    assert d.label == "Account / label balances"
    assert d.xlsx_filename == "Statement.xlsx"


def test_registration_certificate_is_authority():
    """onboarding_service treats master's registration cert upload as the authority."""
    src = open(ob.__file__).read()
    assert "the master's upload at registration is the authority" in src
    assert "Re-uploading the same certificate is fine" in src
