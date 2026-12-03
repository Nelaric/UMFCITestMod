# Copyright (c) 2026 Nelaric Contributors
"""Resolve the UE 5.6.1 installation registered by the Epic Games Launcher."""

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

VERSION = (5, 6, 1)
LAUNCHER_MANIFEST = Path("Library/Application Support/Epic/UnrealEngineLauncher/LauncherInstalled.dat")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native(arch):
    machine = {"x64": "x86_64", "arm64": "arm64"}[arch]
    require(sys.platform == "darwin" and platform.machine() == machine, f"Expected a native {machine} macOS runner.")
    return machine


def launcher_installation(manifest):
    require(manifest.is_file(),
            "Epic Games Launcher has no installation registry for this runner user. Install UE 5.6.1 in Launcher.")
    records = json.loads(manifest.read_text(encoding="utf-8-sig"))["InstallationList"]
    matches = set()
    for record in records:
        if record.get("AppName") not in {"UE_5.6", "UE_5.6.1"} or not record.get("InstallLocation"):
            continue
        installation = Path(record["InstallLocation"])
        version_file = installation / "Engine/Build/Build.version"
        if installation.is_absolute() and version_file.is_file():
            version = json.loads(version_file.read_text(encoding="utf-8-sig"))
            if tuple(version[key] for key in ("MajorVersion", "MinorVersion", "PatchVersion")) == VERSION:
                matches.add(installation.resolve())
    require(len(matches) == 1, "Expected exactly one completed UE 5.6.1 installation in Epic Games Launcher.")
    return matches.pop()


def prepare(work, arch):
    machine = native(arch)
    installation = launcher_installation(Path.home() / LAUNCHER_MANIFEST)
    engine = installation / "Engine"
    editor = engine / "Binaries/Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor"
    require(editor.is_file(), f"The Launcher installation is missing {editor}.")
    architectures = subprocess.check_output(["lipo", "-archs", editor], text=True).split()
    require(machine in architectures, f"The installed Epic Editor lacks the native {machine} slice.")
    for tool in ("Build/InstalledBuild.txt", "Binaries/DotNET/AutomationTool/AutomationTool.dll",
                 "Binaries/Mac/UnrealPak", "Binaries/Mac/ShaderCompileWorker"):
        require((engine / tool).is_file(), f"The official UE installation is missing {tool}.")
    subprocess.run(["xcrun", "--sdk", "macosx", "--find", "metal"], check=True)

    dotnet = sorted((engine / "Binaries/ThirdParty/DotNet").glob(f"*/mac-{arch}/dotnet"))
    require(dotnet, f"The Epic installation has no bundled .NET SDK for {arch}.")
    dotnet_root = dotnet[-1].parent
    work.mkdir(parents=True, exist_ok=True)
    (work / "UE").symlink_to(installation, target_is_directory=True)
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as output:
        output.write(f"{dotnet_root}\n")
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
        output.write(f"DOTNET_ROOT={dotnet_root}\n")
    print(f"Found Epic Games Launcher UE 5.6.1 for Mac/{arch} at {installation}.", flush=True)


if __name__ == "__main__":
    directory, architecture = sys.argv[1:]
    prepare(Path(directory).resolve(), architecture)
