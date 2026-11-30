"""Interprète les commandes de l’assistant et affiche leurs résultats dans le terminal."""

import argparse
import sys
from collections.abc import Collection, Sequence
from pathlib import Path

from .brassage import Suite, calculer_suites, retraits_brassage
from .bedrock import import_inventory
from .catalogue import (
    POTION_PREFIXES, WATER_BOTTLE_ALIASES, Catalogue, ErreurCatalogue, charger_catalogue, nom_court,
)
from .inventaire import (
    ErreurInventaire, ajouter_au_stock, lire_inventaire, mettre_a_jour_stock, vider_inventaire,
)
from .powershell import CommandInstallationError, install_command


ADD_EXAMPLE = "potions -a ghast_tear 6"
BATCH_EXAMPLE = "potions -am blaze_powder 3 ghast_tear 6"
REGULAR_POTION_PREFIX = POTION_PREFIXES["potion"] + ":"
UNKNOWN_INGREDIENT = "l'ingredient que vous avez cherche n'existe pas"
INVENTORY_USAGE = 'Choisis un seul mode : potions -i -l ["Nom du monde"] ou potions -i -d.'
COMMANDS = (
    ("--help", "-h", "help", "Afficher l’aide."),
    ("--list", "-l", "list", "Lister les potions réalisables."),
    ("--recipes", "-r", "recipes", "POTION : afficher toutes ses recettes réalisables."),
    ("--brew", "-b", "brew", "POTION : demander la quantité et brasser la potion."),
    ("--show", "-s", "show", "Afficher l’inventaire."),
    ("--inventaire", "-i", "inventory", "-l [NOM DU MONDE] ou -d : recharger le stock Bedrock."),
    ("--clear", "-c", "clear", "Vider l’inventaire."),
    ("--delete", "-d", "delete", "OBJET QUANTITÉ : retirer un objet du stock."),
    ("--search", "-sch", "search", "INGRÉDIENT : chercher par nom dans le catalogue."),
    ("--add", "-a", "add", "OBJET QUANTITÉ : ajouter un objet au stock."),
    ("--add_multiple", "-am", "batch", "OBJET QUANTITÉ ... : ajouter plusieurs paires."),
    ("--install", None, "install", "Enregistrer la commande potions dans PowerShell."),
)


class CommandError(ValueError):
    """Signale une option inconnue ou des arguments incompatibles avec la commande."""


def make_parser() -> argparse.ArgumentParser:
    """Construit le parseur et son aide à partir des options et alias déclarés dans COMMANDS.
    """
    parser = argparse.ArgumentParser(
        prog="potions",
        description="Consulter les brassages réalisables et gérer l’inventaire local.",
        epilog=(
            "Exemples :\n"
            "  potions -h\n"
            "  potions -s\n"
            '  potions -i -l "Mon monde"\n'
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
    """Convertit une suite de chiffres ASCII en entier strictement positif. Une saisie
    invalide lève ValueError.
    """
    if raw.isascii() and raw.isdecimal():
        quantity = int(raw)
        if quantity > 0:
            return quantity
    raise ValueError("Quantité invalide")


def display_name(name: str) -> str:
    """Affiche une potion ordinaire par son effet et conserve le contenant des autres potions."""
    return name.removeprefix(REGULAR_POTION_PREFIX)


def resolve_name(name: str, available: Collection[str]) -> str:
    """Résout un effet seul en identifiant de potion ordinaire si le nom exact est absent."""
    name = nom_court(name)
    regular_potion = REGULAR_POTION_PREFIX + name
    if name not in available and regular_potion in available:
        return regular_potion
    return name


def validate_additions(
    args: Sequence[str], catalogue: Catalogue
) -> tuple[dict[str, int], list[str]]:
    """Valide les paires nom-quantité à l’aide du catalogue. Cumule les ajouts valides par nom
    court et retourne les avertissements dans l’ordre de saisie.
    """
    additions: dict[str, int] = {}
    warnings = []
    ingredients = catalogue.ingredients
    for index in range(0, len(args), 2):
        name = nom_court(args[index])
        if index + 1 == len(args):
            warnings.append(f"Quantité manquante pour {name}.")
            continue
        stock_name = resolve_name(name, ingredients)
        if stock_name not in ingredients:
            warnings.append(f"{UNKNOWN_INGREDIENT} ({name}).")
            continue
        try:
            quantity = parse_quantity(args[index + 1])
        except ValueError:
            warnings.append(f"Quantité invalide pour {name}. Entrez un entier positif.")
            continue
        stock_name = WATER_BOTTLE_ALIASES.get(stock_name, stock_name)
        additions[stock_name] = additions.get(stock_name, 0) + quantity
    return additions, warnings


def print_recipe(recipe: Suite) -> None:
    """Affiche la potion de départ, les étapes dans leur ordre de brassage et les totaux de
    réactifs triés par nom.
    """
    print(f"Départ : {display_name(recipe.depart)}")
    for step in recipe.etapes:
        print(f"  {step.reactif} → {display_name(step.arrivee)}")
    print("Réactifs :")
    for reagent, total in sorted(recipe.total_reactifs.items()):
        print(f"  {reagent} : {total}")


def brew_potions(target: str, catalogue: Catalogue, inventory_path: Path) -> None:
    """Demande la quantité de la potion cible, puis enregistre les retraits et les ajouts ensemble.
    Lève `CommandError` si la saisie est invalide ou annulée, et `ErreurInventaire`
    si le stock est insuffisant ou si l’inventaire ne peut pas être lu ou mis à jour.
    """
    try:
        quantity = parse_quantity(input("Combien de potions veux-tu créer ? ").strip())
    except (EOFError, KeyboardInterrupt) as error:
        raise CommandError("Brassage annulé.") from error
    except ValueError as error:
        raise CommandError("Saisis un nombre entier strictement positif.") from error

    stock = {name: entry.nombre for name, entry in lire_inventaire(inventory_path).items()}
    recipes = calculer_suites(catalogue, stock).get(target, [])
    withdrawals = retraits_brassage(recipes, stock, quantity)
    if withdrawals is None:
        raise ErreurInventaire(f"Stock insuffisant pour créer {quantity} × {display_name(target)}.")

    mettre_a_jour_stock(inventory_path, {target: quantity}, retraits=withdrawals)
    print(f"Ajout à l’inventaire : {quantity} × {display_name(target)}.")


def main(
    argv: Sequence[str] | None = None,
    *,
    chemin_inventaire: Path | None = None,
    dossier_recettes: Path | None = None,
) -> int:
    """Exécute la commande à partir de `argv` ou des arguments du terminal, avec des chemins
    de données facultatifs. Retourne 0 en cas de succès, 1 pour une erreur de données ou
    d’accès et 2 pour une saisie invalide, même si une partie du lot a été enregistrée.
    """
    args = sys.argv[1:] if argv is None else argv
    parser = make_parser()
    if not args:
        parser.print_help()
        return 0

    try:
        if not any(args[0] in (flag, alias) for flag, alias, _, _ in COMMANDS):
            raise CommandError(f"Commande inconnue ({args[0]}).")
        # Seule l’option initiale est analysée par argparse. Le reste forme les données.
        command = parser.parse_args(args[:1]).command
        values = args[1:]
        # Après l’option d’import, les deux alias désignent la source du stock.
        world_name = None
        if command == "inventory":
            if not values or values[0] not in {"-l", "-d"}:
                raise CommandError(INVENTORY_USAGE)
            if len(values) > 1:
                if values[0] != "-l" or len(values) != 2 or values[1].startswith("-"):
                    raise CommandError(INVENTORY_USAGE)
                world_name = values[1].strip()
                if not world_name:
                    raise CommandError("Le nom du monde doit contenir au moins un caractère.")
        if command in {"help", "list", "show", "clear", "install"} and values:
            raise CommandError(f"{args[0]} ne prend aucun argument.")
        if command == "help":
            parser.print_help()
            return 0
        if command == "install":
            for profile in install_command():
                print(f"Alias potions enregistré dans {profile}")
            print("Ouvre un nouveau terminal PowerShell, puis tape potions --help.")
            return 0
        if command in {"add", "batch"} and not values:
            print(ADD_EXAMPLE if command == "add" else BATCH_EXAMPLE)
            parser.print_help(file=sys.stderr)
            return 2
        if command in {"add", "delete"} and len(values) != 2:
            raise CommandError(f"--{command} exige exactement une paire OBJET QUANTITÉ.")
        if command in {"recipes", "brew"} and len(values) != 1:
            raise CommandError(f"--{command} exige exactement un nom de potion.")
        if command == "search":
            if len(values) != 1:
                raise CommandError("--search exige exactement un nom ou un fragment de nom.")
            query = nom_court(values[0].strip().casefold())
            if not query:
                raise CommandError("--search exige un nom ou un fragment de nom non vide.")

        inventory_path = chemin_inventaire
        if inventory_path is None:
            try:
                inventory_path = Path.home() / ".potions" / "inventaire.json"
            except RuntimeError as error:
                raise ErreurInventaire("Impossible de localiser le dossier personnel.") from error
        # L’affichage, le vidage et le retrait se fondent sur le fichier de stock.
        if command == "show":
            inventory = lire_inventaire(inventory_path)
            if not inventory:
                print("L’inventaire est vide.")
            for name in sorted(inventory, key=display_name):
                print(f"{display_name(name)} : {inventory[name].nombre}")
            return 0

        if command == "clear":
            vider_inventaire(inventory_path)
            print("L’inventaire est vide.")
            return 0
        if command == "delete":
            name = nom_court(values[0])
            try:
                quantity = parse_quantity(values[1])
            except ValueError as error:
                raise CommandError("Saisis un nombre entier strictement positif.") from error
            if ":" not in name:
                name = resolve_name(name, lire_inventaire(inventory_path).keys())
            mettre_a_jour_stock(inventory_path, {}, retraits={name: quantity}, supprimer_epuise=True)
            print(f"Retrait de l’inventaire : {quantity} × {display_name(name)}.")
            return 0

        recipes_path = dossier_recettes
        if recipes_path is None:
            recipes_path = Path(__file__).resolve().parents[1] / "bedrock-samples-main/behavior_pack/recipes"
        catalogue = charger_catalogue(recipes_path)

        if command == "inventory":
            name, count, method = import_inventory(values[0], inventory_path, catalogue, world_name=world_name)
            source = f"du monde « {name} »" if values[0] == "-l" else f"de {name}"
            print(f"Inventaire {source} importé depuis {method} : {count} objet(s) de brassage.")
            return 0

        if command == "search":
            matching = sorted({
                display_name(name) for name in catalogue.ingredients if query in name.casefold()
            })
            if matching:
                print("\n".join(matching))
            else:
                print(f"Aucun ingrédient trouvé pour « {values[0]} ».")
            return 0

        if command in {"add", "batch"}:
            additions, warnings = validate_additions(values, catalogue)
            for warning in warnings:
                print(f"Avertissement : {warning}", file=sys.stderr)
            if warnings:
                parser.print_help(file=sys.stderr)
            # Les paires valides sont enregistrées même si d’autres ont produit un avertissement.
            if additions:
                ajouter_au_stock(inventory_path, additions)
            return 2 if warnings else 0

        target = None
        if command in {"recipes", "brew"}:
            target = resolve_name(values[0], catalogue.potions)
            if target not in catalogue.potions:
                raise CommandError(f"Potion inconnue ({display_name(target)}).")
            if command == "brew":
                brew_potions(target, catalogue, inventory_path)
                return 0

        # La liste et le détail des recettes partagent la même recherche dans le stock courant.
        stock = {name: entry.nombre for name, entry in lire_inventaire(inventory_path).items()}
        recipes = calculer_suites(catalogue, stock)
        if target is None:
            if recipes:
                print("\n".join(sorted(map(display_name, recipes))))
            else:
                print("Aucune potion réalisable.")
        else:
            matching = recipes.get(target, [])
            if not matching:
                print(f"Aucune recette réalisable pour {display_name(target)}.")
            for index, recipe in enumerate(matching):
                if index:
                    print()
                print_recipe(recipe)
        return 0
    except CommandError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        parser.print_help(file=sys.stderr)
        return 2
    except (ErreurCatalogue, ErreurInventaire, CommandInstallationError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
