# Assistant de brassage de potions Bedrock

La commande `potions` utilise ton inventaire local pour lister les potions réalisables et afficher toutes les suites qui mènent à une potion donnée.

## Installation et tests

Depuis le dossier de remise, avec Python 3.10 ou ultérieur, exécute ces commandes dans PowerShell.

```powershell
python -m venv .venv
python -m pip install --editable .
python -m pip install pytest
python -m pytest -q
```

L’exécutable se trouve dans `.venv\Scripts\potions.exe`. Après activation de l’environnement virtuel, tu peux l’appeler par son nom depuis n’importe quel dossier. Tu peux aussi appeler l’exécutable par son chemin complet.

Pour utiliser `potions` dans les nouveaux terminaux PowerShell sans activer l’environnement, exécute une fois cette commande depuis le dossier du projet.

```powershell
.\.venv\Scripts\potions.exe --install
```

L’option enregistre l’alias dans le profil de ton compte pour les versions de PowerShell trouvées. Ouvre un nouveau terminal et tape `potions --help`. Si tu déplaces le projet, relance l’option depuis le nouvel exécutable pour mettre à jour le chemin. Pour retirer l’alias, supprime la ligne marquée `# assistant-potions: alias potions` dans les profils indiqués par la commande.

## Démonstration

Au premier ajout valide, la commande crée `~/.potions/inventaire.json`. Cette démonstration suppose un stock vide. Les ajouts se cumulent si tu relances les commandes.

```text
potions --help
potions -am potion_type:water 1 nether_wart 1 ghast_tear 1
potions -s
potions -l
potions -r potion_type:regeneration
```

`potions -s` affiche les trois entrées en ordre alphabétique. `potions -l` affiche `potion_type:awkward`, `potion_type:mundane` et `potion_type:regeneration`. La dernière commande affiche cette suite.

```text
Départ : potion_type:water
  nether_wart → potion_type:awkward
  ghast_tear → potion_type:regeneration
Réactifs :
  ghast_tear : 1
  nether_wart : 1
```

Pour retirer deux unités de `ghast_tear`, utilise `potions -d ghast_tear 2` ou `potions --delete ghast_tear 2`. Utilise le nom affiché par `potions -s` et une quantité entière positive. Si le stock est insuffisant, la commande refuse le retrait et conserve le stock. Quand la quantité atteint zéro, l’objet disparaît de l’inventaire.

Pour vider tout l’inventaire, utilise `potions -c` ou `potions --clear`.

Pour brasser, lance `potions --brew potion_type:regeneration` ou `potions -b potion_type:regeneration`, puis saisis le nombre de potions à créer. La commande utilise la recette la plus courte qui couvre tout le lot. Elle retire les potions de départ et les réactifs, puis enregistre les potions obtenues dans la même mise à jour. Si le stock est insuffisant, elle refuse le lot.

Pour retrouver le nom d’un ingrédient de brassage dans le catalogue, utilise `potions --search ghast` ou `potions -sch ghast`. La recherche accepte un nom complet ou partiel, ignore la casse et affiche les résultats en ordre alphabétique. Par exemple, `ghast` donne `ghast_tear`.

Les noms utilisés pour les ajouts et les recettes respectent la casse. Tu peux les saisir avec le préfixe `minecraft:` ou sous leur forme courte. Un lot applique les paires valides ensemble et signale chaque paire rejetée. Les codes de sortie sont `0` pour une commande réussie, `1` pour une erreur de données ou d’accès et `2` pour une erreur de saisie, y compris un lot partiellement appliqué.

Si un arrêt forcé laisse le fichier `~/.potions/inventaire.json.lock` et que les ajouts signalent que le verrou existe, assure-toi que tous les processus `potions` sont arrêtés. Supprime alors uniquement `inventaire.json.lock`, puis relance la commande.

## Importer l’inventaire Minecraft Bedrock

`potions --inventaire` (ou `potions -i`) exige un seul mode. Utilise `-i -l "Nom du monde"` pour un monde local et `-i -d` pour un serveur dédié. Utilisés seuls, `-l` liste les potions réalisables et `-d` retire un objet du stock.

Un import remplace le stock local par les ingrédients et potions reconnus dans les 36 emplacements de l’inventaire principal et de la barre rapide. Range les ingrédients à importer dans ces emplacements. Les quantités identiques s’additionnent au sein du même inventaire et un nouvel import reprend les quantités de la source. Si la lecture échoue, `potions` garde son dernier stock. L’import est en lecture seule côté jeu. Un changement fait uniquement dans `potions` est remplacé au prochain import.

### Monde local sur Windows

```powershell
potions -i -l "Mon monde"
```

Utilise le nom exact affiché dans Minecraft. Si tu n’as qu’un seul monde, `potions -i -l` suffit. La commande repère le dossier avec son fichier `levelname.txt` et affiche la source qu’elle a utilisée.

#### Monde fermé

Une fois, installe le projet avec l’option `bedrock-local` dans un environnement **Python 3.12** sous Windows. Cette version dispose d’un paquet LevelDB déjà compilé.

```powershell
python -m pip install -e ".[bedrock-local]"
```

Après **Sauvegarder et quitter**, la commande importe l’inventaire du joueur local depuis une copie temporaire de la base. Ce mode fonctionne sans add-on.

Si les sauvegardes sont dans un emplacement particulier, indique le dossier qui contient les mondes avec `$env:POTIONS_BEDROCK_WORLDS = 'C:\chemin\vers\minecraftWorlds'`. En cas de noms identiques dans le même dossier, renomme un monde dans Minecraft. [Emplacement des sauvegardes Bedrock](https://learn.microsoft.com/en-us/minecraft/creator/documents/bedrockserver/getting-started?view=minecraft-bedrock-stable#using-existing-worlds)

#### Monde ouvert

Si Minecraft tient la sauvegarde ouverte, la même commande lit le dernier export du monde dans le journal de l’add-on. Configure l’add-on une fois.

1. Depuis le dépôt, prépare le pack avec `Compress-Archive -Path .\bedrock_inventory_pack\* -DestinationPath .\potions-bedrock.zip`, puis `Rename-Item -LiteralPath .\potions-bedrock.zip -NewName potions-bedrock.mcpack`.
2. Ouvre le fichier `potions-bedrock.mcpack` dans Minecraft, active **Inventaire pour potions** dans les packs de comportement du monde et active les commandes de triche pour utiliser `/scriptevent`.
3. Dans **Paramètres → Créateur**, active le fichier du journal de contenu. Dans le monde, exécute une fois `/scriptevent potions:world Mon monde`, avec le nom exact affiché par Minecraft.

Le pack journalise l’inventaire à ton arrivée et quand il change. `potions` recharge son stock uniquement quand tu lances `-i -l`. Si le journal se trouve ailleurs que dans `%APPDATA%\Minecraft Bedrock\logs`, indique son dossier avec `$env:POTIONS_BEDROCK_LOGS = 'C:\chemin\vers\logs'`. [Journal de contenu Bedrock](https://learn.microsoft.com/en-us/minecraft/creator/documents/scripting/debugging-scripts)

### Serveur Bedrock dédié

1. Installe le dossier `bedrock_inventory_pack` dans le dossier `behavior_packs` du serveur et ajoute l’entrée suivante à la liste du fichier `world_behavior_packs.json` de son monde. Active aussi `allow-cheats=true` dans `server.properties`.

   ```json
   {"pack_id": "d577d2e2-4e25-49a4-b37a-a1e0d79c958e", "version": [1, 0, 1]}
   ```

2. Démarre le serveur via le relais, depuis la machine où le serveur est installé. Le deuxième argument est le gamertag exact du joueur à importer.

   ```powershell
   python -m assistant_potions.bedrock_relay "C:\Bedrock\bedrock_server.exe" "TonGamertag"
   ```

3. Avec ce joueur connecté, lance `potions -i -d` depuis un autre terminal sur cette machine. Le relais écoute uniquement sur `127.0.0.1:8765`. Pour changer de port, passe `--port` au relais et règle `POTIONS_BEDROCK_PORT` dans le terminal de `potions` sur la même valeur. Pour arrêter le serveur, utilise Ctrl+C dans le terminal du relais.

## Flux des données

1. [catalogue.py](assistant_potions/catalogue.py) lit les JSON de brassage et construit les transitions. Les changements de contenant conservent l’effet de la potion.
2. [inventaire.py](assistant_potions/inventaire.py) lit les quantités. Lors d’un ajout, il relit le stock sous verrou et remplace le fichier en une seule opération.
3. [brassage.py](assistant_potions/brassage.py) parcourt les transitions depuis chaque potion en stock. Chaque branche suit ses états visités et ses quantités de réactifs.
4. [cli.py](assistant_potions/cli.py) valide la commande et affiche le stock, les potions réalisables ou le détail des recettes.

## Index de la remise

- [Énoncé et instructions de remise](enonce-etc.md)
- [Données Bedrock fournies](bedrock-samples-main/behavior_pack/recipes/)
- [Tests pytest](tests/)
- [Skills du projet](.agents/skills/)
- [Prompt d’implantation](docs/dev/definition-init/planning/plan-execution-logs/02-prompt.md)
- [Brainstorming et journal](docs/dev/definition-init/brainstorm/brainstorm.md)
- [Spécification et journaux](docs/dev/definition-init/spec/specification.md)
- [Plan et journaux de planification](docs/dev/definition-init/planning/plan.md)
- [Journal d’exécution et résultats](docs/dev/definition-init/planning/plan-execution-logs/01-verifications.md)
