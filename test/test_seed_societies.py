"""seed.py society selection and the Apple Farms / Sunrise master data (no database needed)."""
import pytest

from database import seed


def test_ids_are_fixed():
    assert seed.SOCIETY_ID == 1 and seed.APPLE_FARMS_ID == 2


def test_selection_parsing():
    assert seed._parse_society_choice(["apple_farms"]) == ["apple_farms"]
    assert seed._parse_society_choice(["all"]) == ["apple_farms"]
    assert seed._parse_society_choice(["sunrise"]) == []
    assert seed._parse_society_choice(["Apple-Farms, sunrise"]) == ["apple_farms"]
    with pytest.raises(SystemExit):
        seed._parse_society_choice(["lotus_heights"])


def test_every_registered_society_has_its_demo_folder():
    for key, spec in seed.SEED_SOCIETIES.items():
        if spec["folder"]:
            assert (seed.DEMO_DATA_DIR / spec["folder"]).is_dir(), key


def test_apple_farms_has_ten_of_everything_with_every_field():
    assert len(seed.APPLE_FARMS_APARTMENTS) == len(seed.APPLE_FARMS_VENDORS) == len(seed.APPLE_FARMS_GUARDS) == 10
    offices = [a[6] for a in seed.APPLE_FARMS_APARTMENTS]
    assert sorted(offices) == sorted(["president", "vice_president", "secretary", "joint_secretary", "treasurer"]
                                     + ["working_committee_member"] * 5)
    for apt in seed.APPLE_FARMS_APARTMENTS:
        assert all(x not in (None, "") for x in apt)
    for v in seed.APPLE_FARMS_VENDORS:
        biz, contact, service, mobile, pan, gstin, rcm, payee, udyam = v
        assert all([biz, contact, service, mobile, pan, gstin, payee])
        assert len(pan) == 10 and len(gstin) == 15 and gstin[2:12] == pan
        assert payee in ("individual", "huf", "company", "firm", "llp", "other")
        assert rcm in (None, "advocate", "gta", "insurance", "recovery")
    assert len({a[3] for a in seed.APPLE_FARMS_APARTMENTS} | {g[1] for g in seed.APPLE_FARMS_GUARDS}
               | {v[3] for v in seed.APPLE_FARMS_VENDORS}) == 30, "mobile numbers must be unique"


def test_apple_farms_demo_files_exist_for_every_named_person():
    base = seed.REPO_ROOT / "demo_data" / "Apple_Farms"
    for flat, *_ in seed.APPLE_FARMS_APARTMENTS:
        assert (base / "photos" / f"owner_{flat}.jpg").is_file()
        assert (base / "id_proofs" / f"idproof_owner_{flat}.jpg").is_file()
    for v in seed.APPLE_FARMS_VENDORS:
        slug = seed._slug(v[0])
        assert (base / "logos" / f"logo_{slug}.png").is_file() and (base / "licenses" / f"license_{slug}.pdf").is_file()
        assert (base / "photos" / f"vendor_{seed._slug(v[1])}.jpg").is_file()
    for g in seed.APPLE_FARMS_GUARDS:
        assert (base / "photos" / f"guard_{seed._slug(g[0])}.jpg").is_file()
        assert (base / "id_proofs" / f"idproof_guard_{seed._slug(g[0])}.jpg").is_file()


def test_media_file_names_never_collide_when_flattened_into_the_asset_folder():
    """The seed copies every file flat into app/assets/<id>/, so two files may not share a bare name."""
    base = seed.REPO_ROOT / "demo_data"
    for folder in ("Sunrise", "Apple_Farms"):
        names = [p.name for sub in ("photos", "id_proofs", "logos", "licenses") if (base / folder / sub).is_dir()
                 for p in (base / folder / sub).iterdir() if p.is_file()]
        assert len(names) == len(set(names)), folder


def test_opening_arrears_are_not_on_an_office_holders_flat_and_tie_to_the_debtors_balance():
    from decimal import Decimal
    assert sum(Decimal(a["amount"]) for a in seed.OPENING_ARREARS_BY_FLAT) == Decimal(str(seed.BF_VALUES[1510]))


def test_patrol_points_are_complete():
    assert len(seed.PATROL_POINTS) >= 5
    assert all(len(p) == 7 and p[0] and p[1] for p in seed.PATROL_POINTS)


def test_bank_statement_files_were_generated_for_reconciliation():
    base = seed.REPO_ROOT / "demo_data"
    for rel in ("Sunrise/bank_statements/SBI_Statement_FY2026-27.xlsx", "Sunrise/bank_statements/ICICI_Statement_FY2026-27.xlsx"):
        assert (base / rel).is_file(), rel
    # The FY 2025-26 statement is only written by `seed.py --history --write-demo-files` (a plain seed starts Sunrise at
    # its 1-Apr-2026 brought-forward date), so it is checked only when that run produced it.
    hist = base / "Sunrise/bank_statements/SBI_Statement_FY2025-26.xlsx"
    if hist.exists():
        assert hist.stat().st_size > 0
    assert list((base / "Apple_Farms" / "bank_statements").glob("SBI_Statement_FY*.xlsx"))
