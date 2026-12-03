"""Run the potion assistant commands and display their results in the terminal."""

import argparse
import os
import sys
from collections.abc import Collection, Sequence
from pathlib import Path

from .brewing import BrewingRecipe, find_brewing_recipes, brewing_withdrawals
from .bedrock import import_inventory
from .catalogue import (
    POTION_PREFIXES, WATER_BOTTLE_ALIASES, Catalogue, CatalogueError, load_catalogue, short_name,
)
from .inventory import (
    InventoryError, add_to_stock, read_inventory, update_stock, clear_inventory,
)
from .powershell import CommandInstallationError, install_command


ADD_EXAMPLE = "potions -a ghast_tear 6"
BATCH_EXAMPLE = "potions -am blaze_powder 3 ghast_tear 6"
REGULAR_POTION_PREFIX = POTION_PREFIXES["potion"] + ":"
UNKNOWN_INGREDIENT = "Unknown ingredient"
INVENTORY_USAGE = 'Choose one mode: potions -i -l ["World name"] or potions -i -d.'
COMMANDS = (
    ("--help", "-h", "help", "Show help."),
    ("--list", "-l", "list", "List potions you can brew."),
    ("--recipes", "-r", "recipes", "POTION: show all available recipes for the potion."),
    ("--brew", "-b", "brew", "POTION: prompt for the quantity and brew the potion."),
    ("--show", "-s", "show", "Show the inventory."),
    ("--json", "-j", "json", "Print the inventory JSON path or open it with -o / --open."),
    ("--inventory", "-i", "inventory", "-l [WORLD NAME] or -d: import Bedrock inventory."),
    ("--clear", "-c", "clear", "Clear the inventory."),
    ("--delete", "-d", "delete", "ITEM QUANTITY: remove items from stock."),
    ("--search", "-sch", "search", "INGREDIENT: search the catalogue by name."),
    ("--add", "-a", "add", "ITEM QUANTITY: add items to stock."),
    ("--add_multiple", "-am", "batch", "ITEM QUANTITY ...: add multiple pairs."),
    ("--install", None, "install", "Register the potions command in PowerShell."),
)


class CommandError(ValueError):
    """Indicate an unknown command or incompatible arguments."""


def make_parser() -> argparse.ArgumentParser:
    """Build the argument parser and help from the declared commands and aliases."""
    parser = argparse.ArgumentParser(
        prog="potions",
        description="Find potions you can brew and manage your local inventory.",
        epilog=(
            "Examples:\n"
            "  potions -h\n"
            "  potions -s\n"
            "  potions -j\n"
            "  potions -j -o\n"
            '  potions -i -l "My World"\n'
            "  potions -i -d\n"
            "  potions -d ghast_tear 2\n"
            "  potions -c\n"
            "  potions -l\n"
            "  potions -r regeneration\n"
            "  potions -b regeneration\n"
            "  potions -sch ghast\n"
            f"  {ADD_EXAMPLE}\n"
            f"  {BATCH_EXAMPLE}"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
        add_help=False,
    )
    commands = parser.add_mutually_exclusive_group()
    for flag, alias, command, description in COMMANDS:
        options = (flag, alias) if alias else (flag,)
        commands.add_argument(
            *options, dest="command", action="store_const", const=command, help=description
        )
    return parser


def parse_quantity(raw: str) -> int:
    """Convert ASCII digits to a positive integer, raising `ValueError` for invalid input."""
    if raw.isascii() and raw.isdecimal():
        quantity = int(raw)
        if quantity > 0:
            return quantity
    raise ValueError("Invalid quantity")


def display_name(name: str) -> str:
    """Display regular potions by effect, keeping the container for other potions."""
    return name.removeprefix(REGULAR_POTION_PREFIX)


def resolve_name(name: str, available: Collection[str]) -> str:
    """Resolve a bare effect to a regular potion if there is no exact match."""
    name = short_name(name)
    regular_potion = REGULAR_POTION_PREFIX + name
    if name not in available and regular_potion in available:
        return regular_potion
    return name


def validate_additions(
    args: Sequence[str], catalogue: Catalogue
) -> tuple[dict[str, int], list[str]]:
    """Validate item-quantity pairs and aggregate valid additions by short name.
    Return warnings in input order.
    """
    additions: dict[str, int] = {}
    warnings = []
    ingredients = catalogue.ingredients
    for index in range(0, len(args), 2):
        name = short_name(args[index])
        if index + 1 == len(args):
            warnings.append(f"Missing quantity for {name}.")
            continue
        stock_name = resolve_name(name, ingredients)
        if stock_name not in ingredients:
            warnings.append(f"{UNKNOWN_INGREDIENT} ({name}).")
            continue
        try:
            quantity = parse_quantity(args[index + 1])
        except ValueError:
            warnings.append(f"Invalid quantity for {name}. Enter a positive integer.")
            continue
        stock_name = WATER_BOTTLE_ALIASES.get(stock_name, stock_name)
        additions[stock_name] = additions.get(stock_name, 0) + quantity
    return additions, warnings


def print_recipe(recipe: BrewingRecipe) -> None:
    """Print the starting potion, brewing steps, and reagent totals sorted by name."""
    print(f"Start: {display_name(recipe.start)}")
    for step in recipe.steps:
        print(f"  {step.reagent} → {display_name(step.result)}")
    print("Reagents:")
    for reagent, total in sorted(recipe.reagent_totals.items()):
        print(f"  {reagent} : {total}")


def brew_potions(target: str, catalogue: Catalogue, inventory_path: Path) -> None:
    """Prompt for a batch size and apply its withdrawals and additions together.
    Raise `CommandError` for invalid or cancelled input and `InventoryError` for
    insufficient stock or a failed inventory read or update.
    """
    try:
        quantity = parse_quantity(input("How many potions do you want to brew? ").strip())
    except (EOFError, KeyboardInterrupt) as error:
        raise CommandError("Brewing cancelled.") from error
    except ValueError as error:
        raise CommandError("Enter a positive integer.") from error

    stock = {name: entry.quantity for name, entry in read_inventory(inventory_path).items()}
    recipes = find_brewing_recipes(catalogue, stock).get(target, [])
    withdrawals = brewing_withdrawals(recipes, stock, quantity)
    if withdrawals is None:
        raise InventoryError(f"Insufficient stock to brew {quantity} × {display_name(target)}.")

    update_stock(inventory_path, {target: quantity}, withdrawals=withdrawals)
    print(f"Added to inventory: {quantity} × {display_name(target)}.")


def open_inventory_json(path: Path) -> None:
    """Open an existing inventory with its Windows file association.

    Raise `InventoryError` if the file is missing or Windows cannot open it.
    """
    if sys.platform != "win32":
        raise InventoryError("Opening the inventory JSON is only supported on Windows.")
    try:
        if not path.is_file():
            raise InventoryError(f"Inventory file not found: {path}")
        os.startfile(path)
    except OSError as error:
        raise InventoryError(f"Could not open the inventory file ({path}): {error}") from error


def main(
    argv: Sequence[str] | None = None,
    *,
    inventory_path: Path | None = None,
    recipes_path: Path | None = None,
) -> int:
    """Run a command from `argv` or the terminal, with optional data paths.
    Return 0 on success, 1 for data or access errors, and 2 for invalid input,
    including a batch that was only partially applied.
    """
    args = sys.argv[1:] if argv is None else argv
    parser = make_parser()
    if not args:
        parser.print_help()
        return 0

    try:
        # Accept the old spelling while advertising only the English flag.
        option = "--inventory" if args[0] == "--inventaire" else args[0]
        if not any(option in (flag, alias) for flag, alias, _, _ in COMMANDS):
            raise CommandError(f"Unknown command ({args[0]}).")
        # Only the first option goes to argparse. The remaining arguments are command data.
        command = parser.parse_args([option]).command
        values = args[1:]
        # After the import option, the short flags select the stock source.
        world_name = None
        if command == "inventory":
            if not values or values[0] not in {"-l", "-d"}:
                raise CommandError(INVENTORY_USAGE)
            if len(values) > 1:
                if values[0] != "-l" or len(values) != 2 or values[1].startswith("-"):
                    raise CommandError(INVENTORY_USAGE)
                world_name = values[1].strip()
                if not world_name:
                    raise CommandError("Enter a non-empty world name.")
        if command == "json" and values and (len(values) != 1 or values[0] not in {"-o", "--open"}):
            raise CommandError("Use potions -j [-o] or potions --json [--open].")
        if command in {"help", "list", "show", "clear", "install"} and values:
            raise CommandError(f"{args[0]} takes no arguments.")
        if command == "help":
            parser.print_help()
            return 0
        if command == "install":
            for profile in install_command():
                print(f"Registered the potions alias in {profile}.")
            print("Open a new PowerShell terminal and run potions --help.")
            return 0
        if command in {"add", "batch"} and not values:
            print(ADD_EXAMPLE if command == "add" else BATCH_EXAMPLE)
            parser.print_help(file=sys.stderr)
            return 2
        if command in {"add", "delete"} and len(values) != 2:
            raise CommandError(f"--{command} requires exactly one ITEM QUANTITY pair.")
        if command in {"recipes", "brew"} and len(values) != 1:
            raise CommandError(f"--{command} requires exactly one potion name.")
        if command == "search":
            if len(values) != 1:
                raise CommandError("--search requires exactly one full or partial name.")
            query = short_name(values[0].strip().casefold())
            if not query:
                raise CommandError("--search requires a non-empty full or partial name.")

        if inventory_path is None:
            try:
                inventory_directory = Path.home() / ".potions"
                inventory_path = inventory_directory / "inventory.json"
                legacy_path = inventory_directory / "inventaire.json"
                if not inventory_path.exists() and legacy_path.exists():
                    inventory_path = legacy_path
            except (OSError, RuntimeError) as error:
                raise InventoryError("Could not locate the inventory file.") from error
        if command == "json":
            path = inventory_path.absolute()
            if values:
                open_inventory_json(path)
            else:
                print(path)
            return 0

        if command == "show":
            inventory = read_inventory(inventory_path)
            if not inventory:
                print("The inventory is empty.")
            for name in sorted(inventory, key=display_name):
                print(f"{display_name(name)} : {inventory[name].quantity}")
            return 0

        if command == "clear":
            clear_inventory(inventory_path)
            print("The inventory is empty.")
            return 0
        if command == "delete":
            name = short_name(values[0])
            try:
                quantity = parse_quantity(values[1])
            except ValueError as error:
                raise CommandError("Enter a positive integer.") from error
            if ":" not in name:
                name = resolve_name(name, read_inventory(inventory_path).keys())
            update_stock(inventory_path, {}, withdrawals={name: quantity}, remove_depleted=True)
            print(f"Removed from inventory: {quantity} × {display_name(name)}.")
            return 0

        if recipes_path is None:
            recipes_path = Path(__file__).resolve().parents[1] / "bedrock-samples-main/behavior_pack/recipes"
        catalogue = load_catalogue(recipes_path)

        if command == "inventory":
            name, count, method = import_inventory(values[0], inventory_path, catalogue, world_name=world_name)
            source = f"for world '{name}'" if values[0] == "-l" else f"for {name}"
            print(f"Imported inventory {source} from {method}: {count} brewing items.")
            return 0

        if command == "search":
            matching = sorted({
                display_name(name) for name in catalogue.ingredients if query in name.casefold()
            })
            if matching:
                print("\n".join(matching))
            else:
                print(f"No ingredients found for '{values[0]}'.")
            return 0

        if command in {"add", "batch"}:
            additions, warnings = validate_additions(values, catalogue)
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
            if warnings:
                parser.print_help(file=sys.stderr)
            # Save valid pairs even when other pairs produced warnings.
            if additions:
                add_to_stock(inventory_path, additions)
            return 2 if warnings else 0

        target = None
        if command in {"recipes", "brew"}:
            target = resolve_name(values[0], catalogue.potions)
            if target not in catalogue.potions:
                raise CommandError(f"Unknown potion ({display_name(target)}).")
            if command == "brew":
                brew_potions(target, catalogue, inventory_path)
                return 0

        # Listing potions and showing recipes share the same stock-based search.
        stock = {name: entry.quantity for name, entry in read_inventory(inventory_path).items()}
        recipes = find_brewing_recipes(catalogue, stock)
        if target is None:
            if recipes:
                print("\n".join(sorted(map(display_name, recipes))))
            else:
                print("You cannot brew any potions with this inventory.")
        else:
            matching = recipes.get(target, [])
            if not matching:
                print(f"No available recipes for {display_name(target)}.")
            for index, recipe in enumerate(matching):
                if index:
                    print()
                print_recipe(recipe)
        return 0
    except CommandError as error:
        print(f"Error: {error}", file=sys.stderr)
        parser.print_help(file=sys.stderr)
        return 2
    except (CatalogueError, InventoryError, CommandInstallationError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
