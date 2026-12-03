"""Test Bedrock recipe loading, normalization, and invalid catalogue handling."""

from pathlib import Path

import pytest

from assistant_potions.catalogue import CatalogueError, Transition, load_catalogue, short_name


RECIPES = Path(__file__).resolve().parents[1] / "bedrock-samples-main/behavior_pack/recipes"


def test_catalogue_bedrock():
    """Verify brewing and container transitions, reagents, and case-preserving prefix removal."""
    catalogue = load_catalogue(RECIPES)
    assert {"potion_type:water", "potion_type:thick"} <= catalogue.potions
    assert "ghast_tear" in catalogue.reagents
    for start, reagent, end in [
        ("potion_type:water", "nether_wart", "potion_type:awkward"),
        ("potion_type:regeneration", "gunpowder", "splash_potion:regeneration"),
        ("splash_potion:regeneration", "dragon_breath", "lingering_potion:regeneration"),
    ]:
        assert Transition(start, reagent, end) in catalogue.by_start[start]
    assert short_name("minecraft:Ghast_Tear") == "Ghast_Tear"


@pytest.mark.parametrize("state", ["missing", "empty", "json", "schema"])
def test_unavailable_catalogue(tmp_path, state):
    """Verify catalogue errors for missing, empty, unreadable, and malformed recipe data."""
    directory = tmp_path / "recipes"
    if state != "missing":
        directory.mkdir()
    if state == "json":
        (directory / "bad.json").write_text("{", encoding="utf-8")
    if state == "schema":
        (directory / "bad.json").write_text(
            '{"minecraft:recipe_brewing_mix": {"input": ""}}', encoding="utf-8"
        )
    with pytest.raises(CatalogueError):
        load_catalogue(directory)
