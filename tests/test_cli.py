"""Vérifie les options, les sorties et les effets de bord de la commande `potions`."""

import json
import os
from contextlib import closing
from io import BytesIO, StringIO
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from assistant_potions.cli import main
from assistant_potions.bedrock_relay import BedrockRelay
from assistant_potions.powershell import ALIAS_MARKER


RECIPES = Path(__file__).resolve().parents[1] / "bedrock-samples-main/behavior_pack/recipes"
WATER = "potion_type:water"
REGENERATION = "potion_type:regeneration"
UNKNOWN_INGREDIENT = "l'ingredient que vous avez cherche n'existe pas"


@pytest.fixture
def inventory(tmp_path):
    """Fournit le chemin d’un inventaire dans le dossier temporaire du test."""
    return tmp_path / ".potions" / "inventaire.json"


@pytest.fixture
def run(inventory):
    """Fournit un appel à la commande qui utilise l’inventaire temporaire du test et accepte
    un catalogue de remplacement.
    """
    def invoke(*args, recipes=RECIPES):
        """Transmet les arguments et les chemins injectés à `main`, puis retourne son code de
        sortie.
        """
        return main(args, chemin_inventaire=inventory, dossier_recettes=recipes)
    return invoke


def write_stock(path, records):
    """Prépare un inventaire de test en créant son dossier et en écrivant les entrées JSON
    fournies.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records), encoding="utf-8")


def create_world(directory, folder, name):
    """Crée les métadonnées et retourne le chemin de la base d’un monde de test."""
    world = directory / folder
    world.mkdir()
    (world / "levelname.txt").write_text(name, encoding="utf-8")
    return world / "db"


@pytest.mark.parametrize("args", [
    ("-i",), ("-i", "-d", "-l"), ("-i", "-l", "-d"), ("-i", "-l", "-l"), ("-i", "-s"),
    ("-i", "-d", "Mon monde"),
])
def test_mode_inventaire_exclusif(args, run, capsys):
    """Soumet plusieurs combinaisons invalides et vérifie le code 2 ainsi que le diagnostic."""
    assert run(*args) == 2
    assert "Choisis un seul mode" in capsys.readouterr().err


def test_import_local(run, inventory, tmp_path, monkeypatch, capsys):
    """Prépare une sauvegarde LevelDB et des exports de deux mondes pour tester l’import local.

    Vérifie le refus sans export lorsque le monde est ouvert, la sélection du bon journal,
    puis le cumul des piles et la conversion des potions depuis la sauvegarde fermée.
    Compare les fichiers de la base avant et après chaque lecture de la sauvegarde.
    """
    if os.name != "nt":
        pytest.skip("La lecture d’un monde fermé utilise le verrou Windows.")
    leveldb = pytest.importorskip("leveldb")
    nbt = pytest.importorskip("nbtlib")
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setenv("POTIONS_BEDROCK_LOGS", str(logs))
    database = create_world(tmp_path, "dossier-opaque", "Mon monde")
    stacks = [
        ["minecraft:ghast_tear", 2], ["minecraft:ghast_tear", 3], ["minecraft:dirt", 4],
        ["minecraft:air", 0], ["minecraft:potion", 1], ["minecraft:splash_potion", 1],
    ]
    items = [
        nbt.Compound({"Name": nbt.String(name), "Count": nbt.Byte(count), "Damage": nbt.Short(0)})
        for name, count in stacks
    ]
    items[-1]["Damage"] = nbt.Short(30)
    data = BytesIO()
    nbt.File({"Inventory": nbt.List[nbt.Compound](items)}).write(data, byteorder="little")
    write_stock(inventory, {"nether_wart": {"nombre": 9}})

    with closing(leveldb.LevelDB(str(database), True)) as saved:
        saved.put(b"~local_player", data.getvalue())
        assert run("--inventaire", "-l", "Mon monde") == 1
        assert "encore ouvert" in capsys.readouterr().err
        assert json.loads(inventory.read_text(encoding="utf-8")) == {"nether_wart": {"nombre": 9}}

        exports = [
            {"request": None, "world": "Mon monde", "items": [["minecraft:ghast_tear", 8]]},
            {"request": None, "world": "Autre monde", "items": [["minecraft:nether_wart", 4]]},
        ]
        lines = [f"[Scripting] POTIONS_INVENTORY {json.dumps(export)}" for export in exports]
        (logs / "ContentLog.txt").write_text("\n".join(lines), encoding="utf-8")
        assert run("-i", "-l", "Mon monde") == 0
        assert "dernier export du journal" in capsys.readouterr().out
        assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"nombre": 8}}

    before = {file.name: file.read_bytes() for file in database.iterdir()}
    assert run("-i", "-l") == 0
    assert "depuis la sauvegarde" in capsys.readouterr().out
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        "ghast_tear": {"nombre": 5}, WATER: {"nombre": 1, "niveau": 1},
        "splash_potion:strong_regeneration": {"nombre": 1, "niveau": 1},
    }
    assert {file.name: file.read_bytes() for file in database.iterdir()} == before

    # Simule une base fermée dont le fichier LOCK a disparu.
    (database / "LOCK").unlink(missing_ok=True)
    before = {file.name: file.read_bytes() for file in database.iterdir()}
    assert run("-i", "-l", "Mon monde") == 0
    assert "depuis la sauvegarde" in capsys.readouterr().out
    assert {file.name: file.read_bytes() for file in database.iterdir()} == before


def test_import_local_sauvegarde_incomplete(run, inventory, tmp_path, monkeypatch, capsys):
    """Tente l’import d’un monde dont le dossier `db` ne contient pas `CURRENT`.

    Vérifie le code d’échec, le chemin signalé et la conservation du stock initial.
    """
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    database = create_world(tmp_path, "dossier-opaque", "Mon monde")
    database.mkdir()
    write_stock(inventory, {"nether_wart": {"nombre": 9}})
    initial = inventory.read_bytes()

    assert run("-i", "-l", "Mon monde") == 1
    assert str(database / "CURRENT") in capsys.readouterr().err
    assert inventory.read_bytes() == initial


def test_import_local_selectionne_le_monde(run, inventory, tmp_path, monkeypatch, capsys):
    """Prépare plusieurs mondes et simule la lecture de leur sauvegarde.

    Vérifie la sélection par nom exact, les diagnostics pour un nom partiel ou une sélection
    ambiguë et la conservation du stock après ces refus.
    """
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    source = create_world(tmp_path, "dossier-1", "Mon monde")
    create_world(tmp_path, "dossier-2", "Autre monde")
    reader = Mock(return_value=b"inventaire")
    monkeypatch.setattr("assistant_potions.bedrock_world.read_player_data", reader)
    monkeypatch.setattr(
        "assistant_potions.bedrock_world.decode_player_inventory",
        Mock(return_value=[["minecraft:ghast_tear", 3]]),
    )

    assert run("-i", "-l", "Mon monde") == 0
    reader.assert_called_once_with(source)
    initial = inventory.read_bytes()
    assert run("-i", "-l", "Mon") == 1
    assert "Aucun monde Bedrock trouvé pour « Mon »" in capsys.readouterr().err
    assert run("-i", "-l") == 1
    assert "Plusieurs mondes Bedrock trouvés" in capsys.readouterr().err
    create_world(tmp_path, "dossier-3", "Mon monde")
    assert run("-i", "-l", "Mon monde") == 1
    assert "Plusieurs mondes se nomment « Mon monde »" in capsys.readouterr().err
    assert inventory.read_bytes() == initial


def test_import_dedie(run, inventory, monkeypatch, capsys):
    """Interroge le relais HTTP avec une console Bedrock simulée et vérifie le stock sauvegardé.

    Vérifie que la consultation reste locale et qu’une déconnexion préserve le dernier stock.
    """
    with BedrockRelay(0, "Alex") as relay:
        stdin = Mock()
        relay.process = SimpleNamespace(stdin=stdin)
        monkeypatch.setenv("POTIONS_BEDROCK_PORT", str(relay.server_port))

        def simulate_bedrock():
            """Vérifie la commande envoyée à Alex, puis simule deux réponses dans la console.

            La première porte un autre identifiant. La seconde fournit le stock au premier
            appel et signale une déconnexion au suivant.
            """
            command = stdin.write.call_args.args[0]
            prefix, payload = command.split(" ", maxsplit=1)
            identifier, payload = payload.split(" ", maxsplit=1)
            assert (prefix, identifier) == ("scriptevent", "potions:inventory")
            query = json.loads(payload)
            assert query["player"] == "Alex"
            if stdin.write.call_count == 1:
                response = {**query, "items": [["minecraft:nether_wart", 3]]}
            else:
                response = {**query, "error": "Le joueur est déconnecté."}
            relay.process.stdout = StringIO(
                'POTIONS_INVENTORY {"request":"un-autre-import","items":[]}\n'
                f"[Scripting] POTIONS_INVENTORY {json.dumps(response)}\n"
            )
            relay.read_console()

        stdin.flush.side_effect = simulate_bedrock
        server = Thread(target=relay.serve_forever, daemon=True)
        server.start()
        try:
            assert run("-s") == 0
            stdin.write.assert_not_called()
            assert run("-i", "-d") == 0
            assert run("--inventaire", "-d") == 1
        finally:
            relay.shutdown()
            server.join()

    assert stdin.write.call_count == 2
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"nether_wart": {"nombre": 3}}
    assert "Le joueur est déconnecté." in capsys.readouterr().err


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_aide_et_stock(option, run, capsys):
    """Appelle les deux variantes de l’aide et vérifie le succès ainsi que la présence des
    options, des arguments et des exemples.
    """
    assert run(option) == 0
    output = capsys.readouterr().out
    for flag in ("--help", "-h", "--list", "-l", "--show", "-s", "--recipes", "-r",
                 "--search", "-sch", "--add", "-a", "--add_multiple", "-am", "--install",
                 "--clear", "-c", "--delete", "-d"):
        assert flag in output
    assert "POTION" in output and "OBJET QUANTITÉ" in output
    assert "potions -a ghast_tear 6" in output
    assert "potions -am blaze_powder 3 ghast_tear 6" in output


@pytest.mark.parametrize("option", ["-s", "--show"])
def test_affichage_stock(option, run, capsys, inventory):
    """Affiche d’abord un inventaire absent et vérifie qu’il reste absent. Écrit ensuite deux
    entrées et vérifie leur affichage trié avec les deux variantes de la commande.
    """
    assert run(option) == 0
    assert capsys.readouterr().out == "L’inventaire est vide.\n"
    assert not inventory.exists()
    write_stock(inventory, {WATER: {"nombre": 2}, "ghast_tear": {"nombre": 1}})
    assert run(option) == 0
    assert capsys.readouterr().out == "ghast_tear : 1\nwater : 2\n"


@pytest.mark.parametrize("option", ["-c", "--clear"])
def test_vider_inventaire(option, run, inventory, tmp_path):
    """Vide un stock sans catalogue et vérifie qu’une deuxième commande réussit aussi."""
    write_stock(inventory, {WATER: {"nombre": 2}, "ghast_tear": {"nombre": 1}})
    for _ in range(2):
        assert run(option, recipes=tmp_path / "absent") == 0
        assert json.loads(inventory.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("option", ["-d", "--delete"])
def test_retirer_du_stock(option, run, inventory, tmp_path):
    """Prépare un stock avec une potion de niveau 2 et lance deux retraits successifs.

    Vérifie que le retrait partiel conserve le niveau et que le retrait total efface l’entrée.
    """
    remaining = {"ghast_tear": {"nombre": 1}}
    write_stock(inventory, {**remaining, WATER: {"nombre": 3, "niveau": 2}})
    assert run(option, f"minecraft:{WATER}", "2", recipes=tmp_path / "absent") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        **remaining, WATER: {"nombre": 1, "niveau": 2},
    }
    assert run(option, "water", "1", recipes=tmp_path / "absent") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == remaining


@pytest.mark.parametrize(("args", "code"), [
    (("-c", "extra"), 2),
    (("-d", "ghast_tear"), 2),
    (("-d", "ghast_tear", "0"), 2),
    (("-d", "ghast_tear", "-1"), 2),
    (("-d", "ghast_tear", "2"), 1),
    (("-d", "nether_wart", "1"), 1),
])
def test_suppression_refusee(args, code, run, inventory):
    """Vérifie que les refus de saisie ou de stock laissent le fichier intact."""
    write_stock(inventory, {"ghast_tear": {"nombre": 1}})
    original = inventory.read_bytes()
    assert run(*args) == code
    assert inventory.read_bytes() == original


def test_ajouts_valides(run, inventory):
    """Ajoute des réactifs seuls et par lots avec les alias longs et courts. Vérifie la
    normalisation du préfixe et le cumul des quantités dans le JSON.
    """
    assert run("--add", "minecraft:ghast_tear", "6") == 0
    assert run("-a", "ghast_tear", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"nombre": 7}}
    assert run("--add_multiple", "blaze_powder", "3", "ghast_tear", "6", "ghast_tear", "2") == 0
    assert run("-am", "blaze_powder", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        "blaze_powder": {"nombre": 4}, "ghast_tear": {"nombre": 15}
    }


def test_recherche_ingredients(run, capsys, inventory):
    """Recherche par fragment ou identifiant complet dans le catalogue avec un inventaire absent.
    Vérifie qu’afficher les correspondances ou leur absence ne crée pas l’inventaire.
    """
    assert run("--search", "GHAST") == 0
    assert capsys.readouterr().out == "ghast_tear\n"
    assert run("-sch", "minecraft:ghast_tear") == 0
    assert capsys.readouterr().out == "ghast_tear\n"
    assert run("-sch", "potion_type:regeneration") == 0
    assert capsys.readouterr().out == "regeneration\n"
    assert run("-sch", "regeneration") == 0
    assert "regeneration" in capsys.readouterr().out.splitlines()
    assert run("-sch", "water_bottle") == 0
    assert capsys.readouterr().out.splitlines() == ["water_bottle", "water_bottles"]
    assert run("-sch", "ingredient_inconnu") == 0
    assert "Aucun ingrédient trouvé" in capsys.readouterr().out
    assert not inventory.exists()


@pytest.mark.parametrize(("option", "example"), [
    ("-a", "potions -a ghast_tear 6"), ("-am", "potions -am blaze_powder 3 ghast_tear 6"),
])
def test_exemples_ajouts(option, example, run, capsys, inventory):
    """Lance chaque option d’ajout sans argument et vérifie le code 2, l’exemple affiché,
    l’aide unique et l’absence de fichier créé.
    """
    assert run(option) == 2
    output = capsys.readouterr()
    assert output.out.strip() == example
    assert output.err.count("usage:") == 1
    assert not inventory.exists()


@pytest.mark.parametrize("args", [
    ("-a", "ghast_tear", "6", "blaze_powder", "3"),
    ("-a", "ghast_tear", "6", "surplus"),
    ("-a", "ghast_tear", "１２"),
    ("-l", "surplus"), ("-s", "surplus"), ("-h", "surplus"),
    ("--lis",), ("--",), ("-ll",), ("-aa", "ghast_tear", "1"),
    ("--search",), ("-sch", "minecraft:"), ("-sch", "ghast", "tear"),
])
def test_ajouts_et_syntaxes_invalides(args, run, capsys, inventory):
    """Soumet des arguments ou des options invalides et vérifie le code 2, l’affichage unique
    de l’aide et l’absence de fichier créé.
    """
    assert run(*args) == 2
    assert capsys.readouterr().err.count("usage:") == 1
    assert not inventory.exists()


def test_lots_partiels(run, capsys, inventory):
    """Soumet un lot mixte et vérifie le code 2, le cumul des paires valides et les
    avertissements suivis de l’aide. Vérifie ensuite qu’un lot entièrement invalide laisse le
    fichier intact.
    """
    assert run("-am", "ghast_tear", "2", "Ghast_Tear", "1", "blaze_powder", "-1",
               "nether_wart", "0", "sugar", "1.5", "ghast_tear", "3", "redstone") == 2
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"nombre": 5}}
    lines = capsys.readouterr().err.splitlines()
    assert len([line for line in lines[:5] if line.startswith("Avertissement")]) == 5
    assert UNKNOWN_INGREDIENT in lines[0]
    assert [index for index, line in enumerate(lines) if line.startswith("usage:")] == [5]

    original = inventory.read_bytes()
    assert run("-am", "sugar", "x", "poudre", "2") == 2
    assert inventory.read_bytes() == original


def test_liste_et_recettes(run, capsys, inventory):
    """Prépare un stock permettant le brassage de régénération, puis vérifie la liste triée et
    chaque ligne de la recette avec les deux variantes des options. Vérifie aussi que les
    consultations préservent le stock.
    """
    assert run("-a", "minecraft:water_bottle", "1") == 0
    assert run("-am", "water", "1", "nether_wart", "1", "ghast_tear", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8"))[WATER]["nombre"] == 2
    original = inventory.read_bytes()
    for option in ("--list", "-l"):
        assert run(option) == 0
        assert capsys.readouterr().out.splitlines() == [
            "awkward", "mundane", "regeneration",
        ]
    for option, potion in (("--recipes", f"minecraft:{REGENERATION}"), ("-r", "regeneration")):
        assert run(option, potion) == 0
        assert capsys.readouterr().out.splitlines() == [
            "Départ : water", "  nether_wart → awkward",
            "  ghast_tear → regeneration", "Réactifs :", "  ghast_tear : 1", "  nether_wart : 1",
        ]
    assert inventory.read_bytes() == original

    assert run("-a", "awkward", "1") == 0
    assert run("-r", REGENERATION) == 0
    assert "Départ : awkward" in capsys.readouterr().out.splitlines()


def test_recettes_sans_resultat(run, capsys):
    """Consulte les brassages avec un stock vide et vérifie le succès et les messages
    d’absence de résultat pour la liste et la potion ciblée.
    """
    assert run("-l") == 0
    assert capsys.readouterr().out.strip() == "Aucune potion réalisable."
    assert run("-r", REGENERATION) == 0
    assert capsys.readouterr().out.strip() == "Aucune recette réalisable pour regeneration."


@pytest.mark.parametrize("option", ["-b", "--brew"])
def test_brassage_du_lot(option, run, inventory, monkeypatch, capsys):
    """Brasse deux potions avec de l’eau stockée sous deux noms et une seule potion intermédiaire.
    Vérifie le retrait de l’eau et des réactifs, le cumul sans changement de niveau et la
    conservation de la potion intermédiaire.
    """
    awkward = "potion_type:awkward"
    write_stock(inventory, {
        WATER: {"nombre": 1}, "water_bottles": {"nombre": 1},
        awkward: {"nombre": 1}, REGENERATION: {"nombre": 1, "niveau": 2},
        "nether_wart": {"nombre": 3}, "ghast_tear": {"nombre": 2},
    })
    monkeypatch.setattr("builtins.input", lambda prompt: "2")

    assert run(option, "regeneration") == 0
    assert "2 × regeneration" in capsys.readouterr().out
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        WATER: {"nombre": 0, "niveau": 1}, "water_bottles": {"nombre": 0},
        awkward: {"nombre": 1, "niveau": 1}, REGENERATION: {"nombre": 3, "niveau": 2},
        "nether_wart": {"nombre": 1}, "ghast_tear": {"nombre": 0},
    }


@pytest.mark.parametrize(("quantity", "expected_code"), [("2", 1), ("0", 2), ("abc", 2)])
def test_brassage_refuse_sans_modifier_le_stock(quantity, expected_code, run, inventory, monkeypatch):
    """Prépare de quoi brasser une potion, puis soumet un lot trop grand ou une quantité invalide.
    Vérifie le code de refus et la conservation du JSON à l’identique.
    """
    write_stock(inventory, {WATER: {"nombre": 2}, "nether_wart": {"nombre": 2},
                            "ghast_tear": {"nombre": 1}})
    original = inventory.read_bytes()
    monkeypatch.setattr("builtins.input", lambda prompt: quantity)

    assert run("-b", REGENERATION) == expected_code
    assert inventory.read_bytes() == original


@pytest.mark.parametrize("args", [
    ("-r",), ("-r", "potion_type:inconnue"), ("-r", WATER, "potion_type:speed"),
])
def test_recettes_invalides(args, run, capsys):
    """Demande une recette sans cible, avec une cible inconnue ou avec deux cibles. Vérifie le
    code 2, le message d’erreur et l’affichage unique de l’aide.
    """
    assert run(*args) == 2
    errors = capsys.readouterr().err
    assert "Erreur" in errors
    assert errors.count("usage:") == 1


def test_catalogue_absent(run, tmp_path, inventory, capsys):
    """Injecte un dossier absent et vérifie que les commandes qui exigent un catalogue
    échouent avec un diagnostic. Vérifie que l’aide et la consultation du stock réussissent
    sans créer d’inventaire.
    """
    directory = tmp_path / "absent"
    for args in (("-l",), ("-r", WATER), ("-a", "ghast_tear", "1"), ("-sch", "ghast")):
        assert run(*args, recipes=directory) == 1
        assert "catalogue" in capsys.readouterr().err
    assert run("-h", recipes=directory) == 0
    assert run(recipes=directory) == 0
    assert run("-s", recipes=directory) == 0
    assert not inventory.exists()


def test_inventaire_corrompu(run, inventory, capsys):
    """Écrit du JSON incomplet, puis vérifie que la lecture et l’ajout signalent une erreur
    d’inventaire et que le fichier conserve son contenu.
    """
    inventory.parent.mkdir()
    inventory.write_bytes(b"{")
    assert run("-s") == 1
    assert "inventaire" in capsys.readouterr().err
    assert run("-a", "ghast_tear", "1") == 1
    assert "inventaire" in capsys.readouterr().err
    assert inventory.read_bytes() == b"{"


def test_echec_de_remplacement(run, inventory, monkeypatch, capsys):
    """Simule un échec de remplacement pendant un ajout. Vérifie le code 1, le diagnostic
    d’inventaire et la conservation du fichier initial.
    """
    write_stock(inventory, {"ghast_tear": {"nombre": 1}})
    original = inventory.read_bytes()

    def fail_replace(source, destination):
        """Lève OSError à la place du remplacement de fichier pour simuler un échec de
        sauvegarde.
        """
        raise OSError("Échec simulé")

    monkeypatch.setattr("assistant_potions.inventaire.os.replace", fail_replace)
    assert run("-a", "ghast_tear", "1") == 1
    assert "inventaire" in capsys.readouterr().err
    assert inventory.read_bytes() == original


def test_install_command_updates_powershell_profiles(run, tmp_path, monkeypatch, capsys):
    """Simule Windows, un profil temporaire et un lanceur. Vérifie que l’installation préserve
    le contenu existant, qu’une répétition est sans effet et qu’un déplacement du lanceur met
    à jour l’unique alias en échappant l’apostrophe.
    """
    profile = tmp_path / "Documents" / "PowerShell" / "profile.ps1"
    profile.parent.mkdir(parents=True)
    original = b"# Commentaire existant\r\nSet-Alias gs Get-ChildItem"
    profile.write_bytes(original)
    launcher = tmp_path / "Old" / "potions.exe"
    monkeypatch.setattr("assistant_potions.powershell.sys.platform", "win32")
    monkeypatch.setattr("assistant_potions.powershell.find_profiles", lambda: [profile])
    monkeypatch.setattr("assistant_potions.powershell.find_launcher", lambda: launcher)

    assert run("--install", recipes=tmp_path / "absent") == 0
    assert str(profile) in capsys.readouterr().out
    first_installation = profile.read_bytes()
    assert first_installation.decode("utf-8-sig").startswith(original.decode() + "\r\n")
    assert str(launcher) in first_installation.decode("utf-8-sig")
    assert run("--install") == 0
    assert profile.read_bytes() == first_installation

    old_launcher = launcher
    launcher = tmp_path / "Dossier d'examen" / "potions.exe"
    assert run("--install") == 0
    updated = profile.read_text(encoding="utf-8-sig")
    escaped_target = str(launcher).replace("'", "''")
    assert f"Set-Alias -Name potions -Value '{escaped_target}'" in updated
    assert updated.count(ALIAS_MARKER) == 1
    assert "Set-Alias gs Get-ChildItem" in updated
    assert str(old_launcher) not in updated


def test_install_command_rejects_extra_arguments(run, monkeypatch, capsys):
    """Remplace l’installateur par un garde, puis soumet un argument superflu. Vérifie le code
    2 et le diagnostic, et échoue si l’installateur est appelé.
    """
    def unexpected_install():
        """Fait échouer le test si la commande invalide atteint l’installateur."""
        pytest.fail("Une commande invalide ne doit pas accéder au profil.")

    monkeypatch.setattr("assistant_potions.cli.install_command", unexpected_install)
    assert run("--install", "surplus") == 2
    assert "--install ne prend aucun argument." in capsys.readouterr().err
