"""Load Bedrock brewing recipes and index their transitions by starting potion."""

import json
from dataclasses import dataclass
from pathlib import Path


MIX_KEY = "minecraft:recipe_brewing_mix"
CONTAINER_KEY = "minecraft:recipe_brewing_container"
CONTAINERS = ("potion", "splash_potion", "lingering_potion")
POTION_PREFIXES = dict(zip(CONTAINERS, ("potion_type", "splash_potion", "lingering_potion")))
EFFECT_NAMES = {"Awkward": "awkward", "Thick": "thick"}
WATER_BOTTLE_ALIASES = dict.fromkeys(("water_bottle", "water_bottles"), "potion_type:water")


class CatalogueError(ValueError):
    """Indicate an unreadable or invalid catalogue, or one with no brewing mix recipes."""


@dataclass(frozen=True)
class Transition:
    """Describe the result of applying a reagent to a starting potion or container."""
    start: str
    reagent: str
    result: str


@dataclass(frozen=True)
class Catalogue:
    """Group known potions, reagents, and transitions indexed by starting potion."""
    potions: frozenset[str]
    reagents: frozenset[str]
    by_start: dict[str, tuple[Transition, ...]]

    @property
    def ingredients(self) -> frozenset[str]:
        """Return all reagent, potion, and supported alias names."""
        aliases = {name for name, potion in WATER_BOTTLE_ALIASES.items() if potion in self.potions}
        return self.reagents | self.potions | aliases


def short_name(name: str) -> str:
    """Remove the `minecraft:` prefix while preserving the rest of the name."""
    return name.removeprefix("minecraft:")


def normalize_potion(name: str) -> str:
    """Validate a container-effect identifier and normalize known effect names.
    Raise `CatalogueError` if the identifier is invalid.
    """
    container, separator, effect = name.partition(":")
    if container not in POTION_PREFIXES.values() or not separator or not effect or ":" in effect:
        raise CatalogueError(f"Invalid potion identifier in the catalogue ({name}).")
    return f"{container}:{EFFECT_NAMES.get(effect, effect)}"


def read_transition(recipe: object, path: Path) -> Transition:
    """Read the input, reagent, and output names from a recipe.
    Raise `CatalogueError` with the file name if a recipe or field is invalid.
    """
    if not isinstance(recipe, dict):
        raise CatalogueError(f"Invalid brewing recipe in {path.name}.")

    fields = []
    for key in ("input", "reagent", "output"):
        value = recipe.get(key)
        if not isinstance(value, str) or not short_name(value).strip():
            raise CatalogueError(f"Invalid {key} field in {path.name}.")
        fields.append(short_name(value))
    return Transition(*fields)


def load_catalogue(directory: Path) -> Catalogue:
    """Load and deduplicate JSON recipes, preserving effects across container changes.
    Raise `CatalogueError` if the recipes are unreadable, invalid, or missing all mix rules.
    """
    mixes = set()
    container_rules = set()
    try:
        for path in sorted(directory.iterdir()):
            if path.suffix != ".json" or path.is_dir():
                continue
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise CatalogueError(f"Invalid recipe document in {path.name}.")
            if MIX_KEY in document:
                recipe = read_transition(document[MIX_KEY], path)
                mixes.add(Transition(
                    normalize_potion(recipe.start), recipe.reagent, normalize_potion(recipe.result)
                ))
            if CONTAINER_KEY in document:
                recipe = read_transition(document[CONTAINER_KEY], path)
                if recipe.start not in CONTAINERS or recipe.result not in CONTAINERS:
                    raise CatalogueError(f"Invalid container type in {path.name}.")
                container_rules.add(recipe)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogueError(f"Could not read the catalogue in {directory} ({error}).") from error

    if not mixes:
        raise CatalogueError(f"No brewing mix recipes in {directory}.")

    potions = {state for mix in mixes for state in (mix.start, mix.result)}
    transitions = set(mixes)
    # Each container rule can use potions created by the preceding rule.
    for container in CONTAINERS:
        prefix = POTION_PREFIXES[container] + ":"
        for rule in (rule for rule in container_rules if rule.start == container):
            target = POTION_PREFIXES[rule.result]
            sources = [potion for potion in potions if potion.startswith(prefix)]
            for source in sources:
                arrival = f"{target}:{source.removeprefix(prefix)}"
                transitions.add(Transition(source, rule.reagent, arrival))
                potions.add(arrival)

    # Sort the transitions to keep traversal order stable.
    indexed = {}
    for transition in sorted(transitions, key=lambda t: (t.start, t.reagent, t.result)):
        indexed.setdefault(transition.start, []).append(transition)
    return Catalogue(
        frozenset(potions),
        frozenset(transition.reagent for transition in transitions),
        {source: tuple(steps) for source, steps in indexed.items()},
    )
