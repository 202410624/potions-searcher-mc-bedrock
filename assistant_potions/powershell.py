"""Install the `potions` alias in the user's PowerShell profiles on Windows."""

import codecs
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import NamedTemporaryFile


ALIAS_MARKER = "# assistant-potions: alias potions"
ALIAS_PREFIX = "Set-Alias -Name potions -Value "
PROFILE_QUERY = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $PROFILE.CurrentUserAllHosts"


class CommandInstallationError(RuntimeError):
    """Indicate a failure to install the alias in a PowerShell profile."""


def find_launcher() -> Path:
    """Find `potions.exe` beside the running program or in the Python scripts directory.
    Raise `CommandInstallationError` if no launcher exists.
    """
    candidates = (
        Path(sys.argv[0]).absolute().with_name("potions.exe"),
        Path(sysconfig.get_path("scripts")) / "potions.exe",
    )
    for launcher in candidates:
        if launcher.is_file():
            return launcher
    raise CommandInstallationError(
        "Could not find potions.exe. Install the project in this Python environment."
    )


def find_profiles() -> list[Path]:
    """Query available PowerShell installations for distinct user profile paths.
    Raise `CommandInstallationError` if no shell is available or a query fails.
    """
    profiles = []
    for name in ("powershell.exe", "pwsh.exe"):
        shell = shutil.which(name)
        if shell is None:
            continue
        try:
            result = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", PROFILE_QUERY],
                check=True, capture_output=True, encoding="utf-8", timeout=15,
            )
        except (OSError, subprocess.SubprocessError, UnicodeError) as error:
            raise CommandInstallationError(
                f"Could not locate the {name} profile."
            ) from error
        profile = Path(result.stdout.strip().lstrip("\ufeff"))
        if not profile.is_absolute():
            raise CommandInstallationError(f"Invalid path for the {name} profile.")
        if profile not in profiles:
            profiles.append(profile)
    if not profiles:
        raise CommandInstallationError("Could not find PowerShell.")
    return profiles


def update_profile(profile: Path, launcher: Path) -> None:
    """Add or update the managed alias while preserving the profile's line endings.
    Escape the launcher path and raise `CommandInstallationError` for signed profiles.
    """
    try:
        original = profile.read_bytes()
    except FileNotFoundError:
        original = b""

    if original.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    elif original.startswith(codecs.BOM_UTF8) or not original:
        encoding = "utf-8-sig"
    else:
        encoding = "utf-8"

    content = original.decode(encoding)
    if "# SIG # Begin signature block" in content:
        raise CommandInstallationError(f"The profile is signed: {profile}")

    line_break = re.search(r"\r\n|\n|\r", content)
    newline = line_break.group() if line_break else "\r\n"
    # PowerShell treats curly quotes as delimiters too.
    target = re.sub("['‘’]", lambda match: match.group() * 2, str(launcher))
    alias = f"{ALIAS_PREFIX}'{target}' {ALIAS_MARKER}{newline}"

    # Replace the first managed alias and discard duplicates.
    lines = []
    installed = False
    for line in content.splitlines(keepends=True):
        if line.startswith(ALIAS_PREFIX) and line.rstrip().endswith(ALIAS_MARKER):
            if not installed:
                lines.append(alias)
                installed = True
        else:
            lines.append(line)
    if not installed:
        if content and not content.endswith(("\n", "\r")):
            lines.append(newline)
        lines.append(alias)

    updated = "".join(lines)
    if updated == content:
        return

    # Windows PowerShell detects UTF-8 with a BOM when the alias includes non-ASCII characters.
    if encoding == "utf-8" and not alias.isascii():
        encoding = "utf-8-sig"
    profile.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=profile.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(updated.encode(encoding))
            temporary.close()
            temporary_path.replace(profile)
        finally:
            temporary.close()
            temporary_path.unlink(missing_ok=True)


def install_command() -> list[Path]:
    """Install the alias on Windows and return the updated profile paths.
    Raise `CommandInstallationError` if installation fails.
    """
    if sys.platform != "win32":
        raise CommandInstallationError("This option requires PowerShell on Windows.")
    launcher = find_launcher()
    profiles = find_profiles()
    for profile in profiles:
        try:
            update_profile(profile, launcher)
        except (OSError, UnicodeError) as error:
            raise CommandInstallationError(
                f"Could not update PowerShell profile {profile}: {error}"
            ) from error
    return profiles
