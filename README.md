# Bedrock Potion Brewing Assistant

Use the `potions` command to find what you can brew with your local inventory and see every available recipe for a potion.

## Installation and tests

From the project directory, run these commands in PowerShell with Python 3.10 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --editable .
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
```

The executable is at `.venv\Scripts\potions.exe`. Activate the virtual environment to use `potions` from any directory, or run the executable by its full path.

To use `potions` in new PowerShell terminals without activating the environment, run this once from the project directory.

```powershell
.\.venv\Scripts\potions.exe --install
```

The command registers the alias in your account's profiles for the PowerShell versions it finds. Open a new terminal and run `potions --help`. If you move the project, run the installer from the new location. To remove the alias, delete the marked `# assistant-potions: alias potions` line from the profiles listed by the command.

## Demo

The first valid addition creates `~/.potions/inventory.json`. If you already have an `inventaire.json` in that directory, the command uses it when `inventory.json` is absent. It reads the old field names and writes `quantity` and `level` when the inventory is next saved.

Run `potions -j` or `potions --json` to print the absolute path to the inventory file, even before it is created.
On Windows, run `potions -j -o` or `potions --json --open` to open an existing inventory file in the app associated with `.json` files.

Start with an empty inventory for this demo. Repeating the additions increases the existing quantities.

```text
potions --help
potions -am water 1 nether_wart 1 ghast_tear 1
potions -s
potions -l
potions -r regeneration
```

`potions -s` shows the three items in alphabetical order. `potions -l` lists `awkward`, `mundane`, and `regeneration`. The last command prints the following recipe.

```text
Start: water
  nether_wart → awkward
  ghast_tear → regeneration
Reagents:
  ghast_tear : 1
  nether_wart : 1
```

- To remove two ghast tears, run `potions -d ghast_tear 2` or `potions --delete ghast_tear 2`. Use the item name shown by `potions -s` and a positive integer. The command rejects withdrawals that exceed the stock and removes entries whose quantity reaches zero.
- To empty the inventory, run `potions -c` or `potions --clear`.
- To brew a batch, run `potions --brew regeneration` or `potions -b regeneration`, then enter the quantity. The command uses the shortest recipe that covers the entire batch. It withdraws the starting potions and reagents, then stores the resulting potions in the same update. The command rejects a batch if stock is insufficient.
- To look up an ingredient, run `potions --search ghast` or `potions -sch ghast`. Search accepts a full or partial name and returns case-insensitive matches in alphabetical order. For example, `ghast` matches `ghast_tear`.

Names in additions and recipe lookups are case-sensitive. Use the short name or include the `minecraft:` prefix. Batch additions apply the valid pairs together and report each rejected pair. The exit codes are `0` for success, `1` for data or access errors, and `2` for invalid input, including a partially applied batch.

If a forced stop leaves an `inventory.json.lock` or `inventaire.json.lock` file and subsequent writes report that the lock exists, make sure every `potions` process has stopped. Remove the lock file and retry.

## Import a Minecraft Bedrock inventory

`potions --inventory` (or `potions -i`) requires one mode. Use `-i -l "World name"` for a local world or `-i -d` for a dedicated server. On their own, `-l` lists potions you can brew and `-d` removes items from stock.

An import replaces the local stock with recognized brewing ingredients and potions from the 36 slots in the main inventory and hotbar. Stacks of the same item are added together. Each import takes a fresh snapshot from its source. A failed import preserves the last stored stock. The game inventory is read-only during import.

### Local world on Windows

```powershell
potions -i -l "My World"
```

Use the exact name displayed in Minecraft. If you have only one world, `potions -i -l` is enough. The command finds the world through its `levelname.txt` file and reports which source it used.

#### Closed world

Install the project with the `bedrock-local` extra in a **Python 3.12** environment on Windows, which has a prebuilt LevelDB package.

```powershell
python -m pip install -e ".[bedrock-local]"
```

After selecting **Save & Quit**, run the import. The command reads the local player's inventory from a temporary copy of the database. This mode works without the add-on.

For a custom save location, set `$env:POTIONS_BEDROCK_WORLDS = 'C:\path\to\minecraftWorlds'` to the directory that contains the worlds. If two worlds in that directory share the same name, rename one in Minecraft. [Bedrock save locations](https://learn.microsoft.com/en-us/minecraft/creator/documents/bedrockserver/getting-started?view=minecraft-bedrock-stable#using-existing-worlds)

#### Open world

While Minecraft holds the world save open, the command reads the most recent export for the world from the add-on's content log. Set up the add-on once.

1. From the project directory, create the pack with `Compress-Archive -Path .\bedrock_inventory_pack\* -DestinationPath .\potions-bedrock.zip`, then run `Rename-Item -LiteralPath .\potions-bedrock.zip -NewName potions-bedrock.mcpack`.
2. Open `potions-bedrock.mcpack` in Minecraft. Enable **Inventory for Potions** in the world's behavior packs and turn on cheats to use `/scriptevent`.
3. Under **Settings → Creator**, enable the content log file. In the world, run `/scriptevent potions:world My World` once, using the exact name displayed in Minecraft.

The pack logs your inventory when you join and whenever it changes. The `potions` command reloads your local stock when you run `-i -l`. If the content log is outside `%APPDATA%\Minecraft Bedrock\logs`, set its directory with `$env:POTIONS_BEDROCK_LOGS = 'C:\path\to\logs'`. [Bedrock content log](https://learn.microsoft.com/en-us/minecraft/creator/documents/scripting/debugging-scripts)

### Dedicated Bedrock server

1. Copy `bedrock_inventory_pack` into the server's `behavior_packs` directory and add the following entry to the world's `world_behavior_packs.json` list. Set `allow-cheats=true` in `server.properties`.

   ```json
   {"pack_id": "d577d2e2-4e25-49a4-b37a-a1e0d79c958e", "version": [1, 0, 1]}
   ```

2. Start the server through the relay on the machine where the server is installed. Pass the exact gamertag of the player whose inventory you want to import.

   ```powershell
   python -m assistant_potions.bedrock_relay "C:\Bedrock\bedrock_server.exe" "YourGamertag"
   ```

3. With the player online, run `potions -i -d` from a second terminal on that machine. The relay listens on `127.0.0.1:8765`. To use another port, pass `--port` to the relay and set `POTIONS_BEDROCK_PORT` to the same value in the terminal running `potions`. To stop the server, press Ctrl+C in the relay terminal.

## Data flow

1. [Catalogue](assistant_potions/catalogue.py) loads brewing recipe JSON and builds transitions. Changes of container preserve the potion effect.
2. [Inventory](assistant_potions/inventory.py) reads item quantities. It reloads stock under an exclusive lock before applying changes and replaces the JSON file atomically.
3. [Brewing](assistant_potions/brewing.py) follows transitions from each potion in stock. Each path tracks its visited states and reagent totals.
4. [CLI](assistant_potions/cli.py) validates commands and reports stock, brewable potions, or recipe details.

## Project references

- [Original assignment and submission instructions](enonce-etc.md)
- [Provided Bedrock recipe data](bedrock-samples-main/behavior_pack/recipes/)
- [Pytest suite](tests/)
- [Project skills](.agents/skills/)
- [Original implementation prompt](docs/dev/definition-init/planning/plan-execution-logs/02-prompt.md)
- [Original brainstorming notes](docs/dev/definition-init/brainstorm/brainstorm.md)
- [Original specification and logs](docs/dev/definition-init/spec/specification.md)
- [Original implementation plan](docs/dev/definition-init/planning/plan.md)
- [Original execution log and results](docs/dev/definition-init/planning/plan-execution-logs/01-verifications.md)
