"""GBM polls are weighted by undivided interest or flat area; a WC poll is one vote per flat and has no toggle."""
import pytest

from app.dash_apps.callbacks.poll_callbacks import normalise_vote_basis
from app.dash_apps.pages.poll_page import GBM_VOTE_BASES, poll_form, vote_basis_choices


@pytest.mark.parametrize("kind", ["no_dues", "all_members"])
def test_gbm_polls_offer_the_two_weights_and_default_to_undivided_interest(kind):
    options, value, locked = vote_basis_choices(kind)
    assert [o["value"] for o in options] == list(GBM_VOTE_BASES) and value == "undivided_interest" and not locked


@pytest.mark.parametrize("kind", ["no_dues", "all_members"])
def test_gbm_poll_keeps_the_area_choice(kind):
    assert vote_basis_choices(kind, "area")[1] == "area"


def test_wc_poll_is_locked_to_one_vote_per_flat():
    options, value, locked = vote_basis_choices("committee", "area")
    assert [o["value"] for o in options] == ["apartment"] and value == "apartment" and locked


def test_an_older_gbm_poll_still_shows_its_stored_basis():
    options, value, locked = vote_basis_choices("all_members", "apartment")
    assert value == "apartment" and locked and len(options) == 1


def test_switching_the_kind_resets_the_weight_to_what_that_kind_allows():
    assert vote_basis_choices("committee", "undivided_interest")[1] == "apartment"
    assert vote_basis_choices("all_members", "apartment")[1] == "apartment"            # an old stored value is shown, not changed
    assert vote_basis_choices("no_dues", None)[1] == "undivided_interest"


@pytest.mark.parametrize("kind,basis,expected", [
    ("committee", "area", ("apartment", None)),
    ("committee", "undivided_interest", ("apartment", None)),
    ("committee", None, ("apartment", None)),
    ("all_members", "area", ("area", None)),
    ("no_dues", "undivided_interest", ("undivided_interest", None)),
    ("no_dues", None, ("undivided_interest", None)),
    ("all_members", "apartment", ("undivided_interest", None)),
])
def test_new_polls_get_a_valid_basis(kind, basis, expected):
    assert normalise_vote_basis(kind, basis) == expected


def test_a_gbm_poll_cannot_be_created_with_hand_made_weights_from_this_screen():
    basis, err = normalise_vote_basis("all_members", "custom")
    assert basis is None and "undivided interest" in err


def _walk(node):
    yield node
    for child in (node.children if isinstance(getattr(node, "children", None), (list, tuple)) else
                  [getattr(node, "children", None)]):
        if child is not None and not isinstance(child, (str, int, float)):
            yield from _walk(child)


def test_the_form_renders_the_toggle_and_no_custom_weight_box():
    ids = {getattr(n, "id", None) for n in _walk(poll_form())}
    assert "poll-vote-basis" in ids and "poll-custom-weights" not in ids


def test_an_existing_poll_cannot_change_its_basis():
    form = poll_form(prefill={"id": 4, "open_to": "all_members", "vote_basis": "area"})
    radio = next(n for n in _walk(form) if getattr(n, "id", None) == "poll-vote-basis")
    assert radio.value == "area" and all(o.get("disabled") for o in radio.options)
