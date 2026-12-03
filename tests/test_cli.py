"""Verify commands, terminal output, and inventory side effects."""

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
UNKNOWN_INGREDIENT = "Unknown ingredient"


@pytest.fixture
def inventory(tmp_path):
    """Provide an inventory path under the test's temporary directory."""
    return tmp_path / ".potions" / "inventory.json"


@pytest.fixture
def run(inventory):
    """Provide a command runner with an isolated inventory and replaceable recipes."""
    def invoke(*args, recipes=RECIPES):
        """Call `main` with the test paths and return its exit code."""
        return main(args, inventory_path=inventory, recipes_path=recipes)
    return invoke


def write_stock(path, records):
    """Create a test inventory file from the supplied records."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records), encoding="utf-8")


def create_world(directory, folder, name):
    """Create world metadata and return the database directory."""
    world = directory / folder
    world.mkdir()
    (world / "levelname.txt").write_text(name, encoding="utf-8")
    return world / "db"


@pytest.mark.parametrize("args", [
    ("-i",), ("-i", "-d", "-l"), ("-i", "-l", "-d"), ("-i", "-l", "-l"), ("-i", "-s"),
    ("-i", "-d", "My World"),
])
def test_exclusive_inventory_mode(args, run, capsys):
    """Verify that conflicting import modes return exit code 2 and a diagnostic."""
    assert run(*args) == 2
    assert "Choose one mode" in capsys.readouterr().err


def test_local_import(run, inventory, tmp_path, monkeypatch, capsys):
    """Check local imports from the matching export log and a closed world save.
    Verify that reading either source leaves the world database unchanged.
    """
    if os.name != "nt":
        pytest.skip("Reading a closed world requires Windows file locking.")
    leveldb = pytest.importorskip("leveldb")
    nbt = pytest.importorskip("nbtlib")
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setenv("POTIONS_BEDROCK_LOGS", str(logs))
    database = create_world(tmp_path, "opaque-folder", "My World")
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
    write_stock(inventory, {"nether_wart": {"quantity": 9}})

    with closing(leveldb.LevelDB(str(database), True)) as saved:
        saved.put(b"~local_player", data.getvalue())
        assert run("--inventory", "-l", "My World") == 1
        assert "still open" in capsys.readouterr().err
        assert json.loads(inventory.read_text(encoding="utf-8")) == {"nether_wart": {"quantity": 9}}

        exports = [
            {"request": None, "world": "My World", "items": [["minecraft:ghast_tear", 8]]},
            {"request": None, "world": "Other World", "items": [["minecraft:nether_wart", 4]]},
        ]
        lines = [f"[Scripting] POTIONS_INVENTORY {json.dumps(export)}" for export in exports]
        (logs / "ContentLog.txt").write_text("\n".join(lines), encoding="utf-8")
        assert run("-i", "-l", "My World") == 0
        assert "latest export in the log" in capsys.readouterr().out
        assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"quantity": 8}}

    before = {file.name: file.read_bytes() for file in database.iterdir()}
    assert run("-i", "-l") == 0
    assert "from the world save" in capsys.readouterr().out
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        "ghast_tear": {"quantity": 5}, WATER: {"quantity": 1, "level": 1},
        "splash_potion:strong_regeneration": {"quantity": 1, "level": 1},
    }
    assert {file.name: file.read_bytes() for file in database.iterdir()} == before

    # Simulate a closed database with no LOCK file.
    (database / "LOCK").unlink(missing_ok=True)
    before = {file.name: file.read_bytes() for file in database.iterdir()}
    assert run("-i", "-l", "My World") == 0
    assert "from the world save" in capsys.readouterr().out
    assert {file.name: file.read_bytes() for file in database.iterdir()} == before


def test_local_import_with_incomplete_save(run, inventory, tmp_path, monkeypatch, capsys):
    """Verify that a missing database marker is reported without replacing the stock."""
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    database = create_world(tmp_path, "opaque-folder", "My World")
    database.mkdir()
    write_stock(inventory, {"nether_wart": {"quantity": 9}})
    initial = inventory.read_bytes()

    assert run("-i", "-l", "My World") == 1
    assert str(database / "CURRENT") in capsys.readouterr().err
    assert inventory.read_bytes() == initial


def test_local_import_selects_world(run, inventory, tmp_path, monkeypatch, capsys):
    """Verify exact world selection and preserve stock after ambiguous or partial matches."""
    monkeypatch.setenv("POTIONS_BEDROCK_WORLDS", str(tmp_path))
    source = create_world(tmp_path, "folder-1", "My World")
    create_world(tmp_path, "folder-2", "Other World")
    reader = Mock(return_value=b"inventory")
    monkeypatch.setattr("assistant_potions.bedrock_world.read_player_data", reader)
    monkeypatch.setattr(
        "assistant_potions.bedrock_world.decode_player_inventory",
        Mock(return_value=[["minecraft:ghast_tear", 3]]),
    )

    assert run("-i", "-l", "My World") == 0
    reader.assert_called_once_with(source)
    initial = inventory.read_bytes()
    assert run("-i", "-l", "My") == 1
    assert "No Bedrock world found for 'My'" in capsys.readouterr().err
    assert run("-i", "-l") == 1
    assert "Multiple Bedrock worlds found" in capsys.readouterr().err
    create_world(tmp_path, "folder-3", "My World")
    assert run("-i", "-l", "My World") == 1
    assert "Multiple worlds are named 'My World'" in capsys.readouterr().err
    assert inventory.read_bytes() == initial


def test_dedicated_server_import(run, inventory, monkeypatch, capsys):
    """Check dedicated imports with a simulated server console and player disconnect."""
    with BedrockRelay(0, "Alex") as relay:
        stdin = Mock()
        relay.process = SimpleNamespace(stdin=stdin)
        monkeypatch.setenv("POTIONS_BEDROCK_PORT", str(relay.server_port))

        def simulate_bedrock():
            """Verify the request for Alex and simulate two console responses.
            Include an unrelated request ID to exercise response matching.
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
                response = {**query, "error": "The player is offline."}
            relay.process.stdout = StringIO(
                'POTIONS_INVENTORY {"request":"another-import","items":[]}\n'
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
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"nether_wart": {"quantity": 3}}
    assert "The player is offline." in capsys.readouterr().err


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_help_and_examples(option, run, capsys):
    """Verify command help, flags, and examples."""
    assert run(option) == 0
    output = capsys.readouterr().out
    for flag in ("--help", "-h", "--list", "-l", "--show", "-s", "--recipes", "-r",
                 "--search", "-sch", "--add", "-a", "--add_multiple", "-am", "--install",
                 "--clear", "-c", "--delete", "-d", "--inventory", "-i", "--json", "-j"):
        assert flag in output
    assert "POTION" in output and "ITEM QUANTITY" in output
    assert "potions -a ghast_tear 6" in output
    assert "potions -am blaze_powder 3 ghast_tear 6" in output
    assert "potions -j -o" in output and "--open" in output


@pytest.mark.parametrize("option", ["-s", "--show"])
def test_show_stock(option, run, capsys, inventory):
    """Verify empty and sorted inventory output with both show options."""
    assert run(option) == 0
    assert capsys.readouterr().out == "The inventory is empty.\n"
    assert not inventory.exists()
    write_stock(inventory, {WATER: {"quantity": 2}, "ghast_tear": {"quantity": 1}})
    assert run(option) == 0
    assert capsys.readouterr().out == "ghast_tear : 1\nwater : 2\n"


@pytest.mark.parametrize("option", ["-j", "--json"])
def test_inventory_json_path(option, tmp_path, monkeypatch, capsys):
    """Verify both options report the same path used for inventory operations."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    inventory = tmp_path / ".potions" / "inventory.json"
    legacy_path = inventory.with_name("inventaire.json")

    assert main([option], recipes_path=tmp_path / "absent") == 0
    assert capsys.readouterr().out == f"{inventory}\n"
    assert not inventory.parent.exists()

    write_stock(legacy_path, {})
    assert main([option]) == 0
    assert capsys.readouterr().out == f"{legacy_path}\n"

    inventory.write_text("{", encoding="utf-8")
    assert main([option]) == 0
    assert capsys.readouterr().out == f"{inventory}\n"


@pytest.mark.parametrize("args", [("-j", "-o"), ("--json", "--open")])
def test_open_inventory_json(args, tmp_path, monkeypatch, capsys):
    """Verify both forms open the selected legacy file through Windows."""
    monkeypatch.setattr("assistant_potions.cli.sys.platform", "win32")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    launcher = Mock()
    monkeypatch.setattr(os, "startfile", launcher, raising=False)
    legacy_path = tmp_path / ".potions" / "inventaire.json"
    write_stock(legacy_path, {})

    assert main(args, recipes_path=tmp_path / "absent") == 0
    launcher.assert_called_once_with(legacy_path)
    assert capsys.readouterr().out == ""


def test_open_inventory_json_errors(run, inventory, monkeypatch, capsys):
    """Verify a missing file and a failed Windows launch report the selected path."""
    monkeypatch.setattr("assistant_potions.cli.sys.platform", "win32")
    launcher = Mock(side_effect=OSError("No associated application"))
    monkeypatch.setattr(os, "startfile", launcher, raising=False)

    assert run("-j", "-o") == 1
    launcher.assert_not_called()
    assert str(inventory) in capsys.readouterr().err
    assert not inventory.exists()

    write_stock(inventory, {})
    assert run("--json", "--open") == 1
    launcher.assert_called_once_with(inventory)
    assert "No associated application" in capsys.readouterr().err


def test_default_inventory_reads_legacy_file(tmp_path, monkeypatch, capsys):
    """Read and update existing stock when the original default filename is present."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    legacy_path = tmp_path / ".potions" / "inventaire.json"
    write_stock(legacy_path, {"ghast_tear": {"nombre": 2}})

    assert main(["--show"]) == 0
    assert capsys.readouterr().out == "ghast_tear : 2\n"
    assert main(["--delete", "ghast_tear", "1"]) == 0
    assert json.loads(legacy_path.read_text(encoding="utf-8")) == {
        "ghast_tear": {"quantity": 1},
    }
    assert not legacy_path.with_name("inventory.json").exists()


@pytest.mark.parametrize("option", ["-c", "--clear"])
def test_clear_inventory(option, run, inventory, tmp_path):
    """Verify that clearing inventory works without a catalogue and can be repeated."""
    write_stock(inventory, {WATER: {"quantity": 2}, "ghast_tear": {"quantity": 1}})
    for _ in range(2):
        assert run(option, recipes=tmp_path / "absent") == 0
        assert json.loads(inventory.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("option", ["-d", "--delete"])
def test_delete_from_stock(option, run, inventory, tmp_path):
    """Verify partial and full withdrawals, including preservation of the potion level."""
    remaining = {"ghast_tear": {"quantity": 1}}
    write_stock(inventory, {**remaining, WATER: {"quantity": 3, "level": 2}})
    assert run(option, f"minecraft:{WATER}", "2", recipes=tmp_path / "absent") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        **remaining, WATER: {"quantity": 1, "level": 2},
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
def test_rejected_deletion(args, code, run, inventory):
    """Verify that invalid or excessive deletions leave inventory unchanged."""
    write_stock(inventory, {"ghast_tear": {"quantity": 1}})
    original = inventory.read_bytes()
    assert run(*args) == code
    assert inventory.read_bytes() == original


def test_valid_additions(run, inventory):
    """Verify prefix normalization and accumulation for individual and batch additions."""
    assert run("--add", "minecraft:ghast_tear", "6") == 0
    assert run("-a", "ghast_tear", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"quantity": 7}}
    assert run("--add_multiple", "blaze_powder", "3", "ghast_tear", "6", "ghast_tear", "2") == 0
    assert run("-am", "blaze_powder", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        "blaze_powder": {"quantity": 4}, "ghast_tear": {"quantity": 15}
    }


def test_ingredient_search(run, capsys, inventory):
    """Verify case-insensitive searches that leave missing inventory files absent."""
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
    assert run("-sch", "unknown_ingredient") == 0
    assert "No ingredients found" in capsys.readouterr().out
    assert not inventory.exists()


@pytest.mark.parametrize(("option", "example"), [
    ("-a", "potions -a ghast_tear 6"), ("-am", "potions -am blaze_powder 3 ghast_tear 6"),
])
def test_addition_examples(option, example, run, capsys, inventory):
    """Verify that missing add arguments show one example and one help message."""
    assert run(option) == 2
    output = capsys.readouterr()
    assert output.out.strip() == example
    assert output.err.count("usage:") == 1
    assert not inventory.exists()


@pytest.mark.parametrize("args", [
    ("-a", "ghast_tear", "6", "blaze_powder", "3"),
    ("-a", "ghast_tear", "6", "surplus"),
    ("-a", "ghast_tear", "１２"),
    ("-l", "surplus"), ("-s", "surplus"), ("-h", "surplus"), ("-j", "surplus"),
    ("-o",), ("-j", "-o", "surplus"),
    ("--lis",), ("--",), ("-ll",), ("-aa", "ghast_tear", "1"),
    ("--search",), ("-sch", "minecraft:"), ("-sch", "ghast", "tear"),
])
def test_invalid_additions_and_syntax(args, run, capsys, inventory):
    """Verify that invalid syntax returns exit code 2 and prints help once."""
    assert run(*args) == 2
    assert capsys.readouterr().err.count("usage:") == 1
    assert not inventory.exists()


def test_partial_batches(run, capsys, inventory):
    """Verify that valid pairs from a mixed batch persist while rejected pairs produce warnings."""
    assert run("-am", "ghast_tear", "2", "Ghast_Tear", "1", "blaze_powder", "-1",
               "nether_wart", "0", "sugar", "1.5", "ghast_tear", "3", "redstone") == 2
    assert json.loads(inventory.read_text(encoding="utf-8")) == {"ghast_tear": {"quantity": 5}}
    lines = capsys.readouterr().err.splitlines()
    assert len([line for line in lines[:5] if line.startswith("Warning")]) == 5
    assert UNKNOWN_INGREDIENT in lines[0]
    assert [index for index, line in enumerate(lines) if line.startswith("usage:")] == [5]

    original = inventory.read_bytes()
    assert run("-am", "sugar", "x", "powder", "2") == 2
    assert inventory.read_bytes() == original


def test_list_and_recipes(run, capsys, inventory):
    """Verify the sorted potion list and detailed recipe output without changing inventory."""
    assert run("-a", "minecraft:water_bottle", "1") == 0
    assert run("-am", "water", "1", "nether_wart", "1", "ghast_tear", "1") == 0
    assert json.loads(inventory.read_text(encoding="utf-8"))[WATER]["quantity"] == 2
    original = inventory.read_bytes()
    for option in ("--list", "-l"):
        assert run(option) == 0
        assert capsys.readouterr().out.splitlines() == [
            "awkward", "mundane", "regeneration",
        ]
    for option, potion in (("--recipes", f"minecraft:{REGENERATION}"), ("-r", "regeneration")):
        assert run(option, potion) == 0
        assert capsys.readouterr().out.splitlines() == [
            "Start: water", "  nether_wart → awkward",
            "  ghast_tear → regeneration", "Reagents:", "  ghast_tear : 1", "  nether_wart : 1",
        ]
    assert inventory.read_bytes() == original

    assert run("-a", "awkward", "1") == 0
    assert run("-r", REGENERATION) == 0
    assert "Start: awkward" in capsys.readouterr().out.splitlines()


def test_no_available_recipes(run, capsys):
    """Verify successful responses when no potion or recipe is available."""
    assert run("-l") == 0
    assert capsys.readouterr().out.strip() == "You cannot brew any potions with this inventory."
    assert run("-r", REGENERATION) == 0
    assert capsys.readouterr().out.strip() == "No available recipes for regeneration."


@pytest.mark.parametrize("option", ["-b", "--brew"])
def test_brew_batch(option, run, inventory, monkeypatch, capsys):
    """Brew a batch using two water aliases, preserving levels and intermediate potions."""
    awkward = "potion_type:awkward"
    write_stock(inventory, {
        WATER: {"quantity": 1}, "water_bottles": {"quantity": 1},
        awkward: {"quantity": 1}, REGENERATION: {"quantity": 1, "level": 2},
        "nether_wart": {"quantity": 3}, "ghast_tear": {"quantity": 2},
    })
    monkeypatch.setattr("builtins.input", lambda prompt: "2")

    assert run(option, "regeneration") == 0
    assert "2 × regeneration" in capsys.readouterr().out
    assert json.loads(inventory.read_text(encoding="utf-8")) == {
        WATER: {"quantity": 0, "level": 1}, "water_bottles": {"quantity": 0},
        awkward: {"quantity": 1, "level": 1}, REGENERATION: {"quantity": 3, "level": 2},
        "nether_wart": {"quantity": 1}, "ghast_tear": {"quantity": 0},
    }


@pytest.mark.parametrize(("quantity", "expected_code"), [("2", 1), ("0", 2), ("abc", 2)])
def test_rejected_batch_preserves_stock(quantity, expected_code, run, inventory, monkeypatch):
    """Verify that invalid quantities and excessive batches preserve the JSON file."""
    write_stock(inventory, {WATER: {"quantity": 2}, "nether_wart": {"quantity": 2},
                            "ghast_tear": {"quantity": 1}})
    original = inventory.read_bytes()
    monkeypatch.setattr("builtins.input", lambda prompt: quantity)

    assert run("-b", REGENERATION) == expected_code
    assert inventory.read_bytes() == original


@pytest.mark.parametrize("args", [
    ("-r",), ("-r", "potion_type:unknown"), ("-r", WATER, "potion_type:speed"),
])
def test_invalid_recipe_requests(args, run, capsys):
    """Verify errors for missing, unknown, and excess recipe targets."""
    assert run(*args) == 2
    errors = capsys.readouterr().err
    assert "Error" in errors
    assert errors.count("usage:") == 1


def test_missing_catalogue(run, tmp_path, inventory, capsys):
    """Verify which commands require a catalogue and which run without it."""
    directory = tmp_path / "absent"
    for args in (("-l",), ("-r", WATER), ("-a", "ghast_tear", "1"), ("-sch", "ghast")):
        assert run(*args, recipes=directory) == 1
        assert "catalogue" in capsys.readouterr().err
    assert run("-h", recipes=directory) == 0
    assert run(recipes=directory) == 0
    assert run("-s", recipes=directory) == 0
    assert not inventory.exists()


def test_corrupt_inventory(run, inventory, capsys):
    """Verify that reading and updating corrupt JSON reports errors without changing the file."""
    inventory.parent.mkdir()
    inventory.write_bytes(b"{")
    assert run("-s") == 1
    assert "inventory" in capsys.readouterr().err
    assert run("-a", "ghast_tear", "1") == 1
    assert "inventory" in capsys.readouterr().err
    assert inventory.read_bytes() == b"{"


def test_failed_replacement(run, inventory, monkeypatch, capsys):
    """Verify that a failed replacement reports the error and preserves the file."""
    write_stock(inventory, {"ghast_tear": {"quantity": 1}})
    original = inventory.read_bytes()

    def fail_replace(source, destination):
        """Simulate a save failure during file replacement."""
        raise OSError("Simulated failure")

    monkeypatch.setattr("assistant_potions.inventory.os.replace", fail_replace)
    assert run("-a", "ghast_tear", "1") == 1
    assert "inventory" in capsys.readouterr().err
    assert inventory.read_bytes() == original


def test_install_command_updates_powershell_profiles(run, tmp_path, monkeypatch, capsys):
    """Verify profile preservation, repeatability, and escaping of the updated launcher path."""
    profile = tmp_path / "Documents" / "PowerShell" / "profile.ps1"
    profile.parent.mkdir(parents=True)
    original = b"# Existing comment\r\nSet-Alias gs Get-ChildItem"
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
    launcher = tmp_path / "Exam folder's files" / "potions.exe"
    assert run("--install") == 0
    updated = profile.read_text(encoding="utf-8-sig")
    escaped_target = str(launcher).replace("'", "''")
    assert f"Set-Alias -Name potions -Value '{escaped_target}'" in updated
    assert updated.count(ALIAS_MARKER) == 1
    assert "Set-Alias gs Get-ChildItem" in updated
    assert str(old_launcher) not in updated


def test_install_command_rejects_extra_arguments(run, monkeypatch, capsys):
    """Verify that extra arguments are rejected before modifying any profile."""
    def unexpected_install():
        """Fail if the invalid command reaches the installer."""
        pytest.fail("An invalid command must leave the profile alone.")

    monkeypatch.setattr("assistant_potions.cli.install_command", unexpected_install)
    assert run("--install", "surplus") == 2
    assert "--install takes no arguments." in capsys.readouterr().err
