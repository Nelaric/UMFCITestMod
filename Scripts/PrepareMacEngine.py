# Copyright (c) 2026 Nelaric Contributors
"""Install the native Cook tools from the pinned, licensed UMFCI release."""

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY = "Nelaric/UMFCI"
RELEASE = "v1.0.1"
SOURCE = "ue-5.6.1-umfci-source.tar.zst"
ASSETS = {
    SOURCE: "e54c08a0acfd654a3db2836a19bbdb702eed10054c47041039ea5dd0c3d370c6",
    "UE-5.6.1-MacOS-x86_64-Editor.tar.zst": "7bbdedb64d26b7215a623c64727bf4a38826534eb93551a2cffa193c0af1bc67",
    "UE-5.6.1-MacOS-x86_64-Game.tar.zst": "a5789a6d0c15ecf5b5338885318d1faa1eefe4cc2866a215e16aac17d4651965",
    "UE-5.6.1-MacOS-arm64-Editor.tar.zst": "c8dadb1f901c8e2aa561f35d3ca7968d1c21c55b4e0896b633bf4ce19ab35ed9",
    "UE-5.6.1-MacOS-arm64-Game.tar.zst": "f80066c988262aaa27b2cb9dd0480cf05593f57c058f48ba8169764e8eef0212",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native(arch):
    machine = {"x64": "x86_64", "arm64": "arm64"}[arch]
    require(sys.platform == "darwin" and platform.machine() == machine, f"Expected a native {machine} macOS runner.")
    return machine


def assets(arch):
    stem = f"UE-5.6.1-MacOS-{native(arch)}"
    return [SOURCE, f"{stem}-Game.tar.zst", f"{stem}-Editor.tar.zst"]


def download(directory, arch):
    require(os.environ.get("GH_TOKEN"), "The runner has no GitHub token for the UE Release download.")
    directory.mkdir(parents=True, exist_ok=True)
    for name in assets(arch):
        path = directory / name
        downloaded = subprocess.run(["gh", "release", "download", RELEASE, "--repo", REPOSITORY, "--pattern", name,
                                     "--output", path], check=False)
        require(downloaded.returncode == 0, f"Could not download {name} from {REPOSITORY} {RELEASE}. "
                "The workflow needs UMFCI_READ_TOKEN if the repository token cannot read that release.")
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == ASSETS[name],
                    f"The private UMFCI asset digest differs for {name}.")
        print(f"Verified {name}", flush=True)


def extract(archive, destination, *members):
    with subprocess.Popen(["zstd", "-dc", archive], stdout=subprocess.PIPE) as source:
        subprocess.run(["tar", "-xf", "-", "-C", destination, *members], stdin=source.stdout, check=True)
        require(source.wait() == 0, f"Invalid compressed archive {archive.name}.")
    archive.unlink()


def cook_dependencies(root, arch):
    # Link libraries and Editor plugins are already supplied by the two native SDKs.
    patterns = [
        "**",
        "!/Engine/Build/Mac/**",
        "!/Engine/Config/**",
        "!/Engine/Content/**",
        "/Engine/Content/Localization/**",
        "!/Engine/Content/Localization/**/en/**",
        "!/Engine/Content/Localization/**/*.locmeta",
        "!/Engine/Shaders/**",
        "!/Engine/Binaries/DotNET/*.dll",
        "!/Engine/Binaries/ThirdParty/fastJSON/**",
        f"!/Engine/Binaries/ThirdParty/DotNet/8.0.300/mac-{arch}/**",
        "!/Engine/Binaries/Mac/BootstrapPackagedGame.app/**",
        "!/Engine/Binaries/Mac/zen",
        "!/Engine/Binaries/Mac/zenserver",
    ]
    (root / ".gitdepsignore").write_text("\n".join(patterns) + "\n", encoding="ascii")


def provision(work, arch):
    stored = work / "engine-inputs"
    source, game, editor = (stored / asset for asset in assets(arch))
    extract(source, work, "UE")
    root = work / "UE"
    engine = root / "Engine"
    extract(game, root)
    extract(editor, root)
    version = json.loads((engine / "Build/Build.version").read_text())
    require(tuple(version[field] for field in ("MajorVersion", "MinorVersion", "PatchVersion")) == (5, 6, 1),
            "The installed SDK does not report UE 5.6.1.")
    xcode = subprocess.check_output(["xcodebuild", "-version"], text=True).splitlines()[0]
    sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-version"], text=True).strip()
    require((xcode, sdk) == ("Xcode 16.4", "15.5"), f"Expected Xcode 16.4 and macOS 15.5 SDK, got {xcode}, {sdk}.")
    subprocess.run(["xcrun", "--sdk", "macosx", "--find", "metal"], check=True)

    exclusions = ("Win32", "Win64", "WinARM64", "Windows", "Linux", "LinuxArm64", "Android", "IOS", "TVOS",
                  "VisionOS", "HoloLens", "Lumin", "PS4", "PS5", "Switch", "XboxOne", "XSX")
    cook_dependencies(root, arch)
    dependency_tool = engine / "Binaries/DotNET/GitDependencies" / f"osx-{arch}/GitDependencies"
    dependency_tool.chmod(0o755)
    subprocess.run([dependency_tool, "--force", "--no-cache", "--threads=4",
                    *(f"--exclude={name}" for name in exclusions)], cwd=root, check=True)
    batch_files = engine / "Build/BatchFiles"
    subprocess.run(["bash", batch_files / "Mac/FixDependencyFiles.sh"], cwd=batch_files / "Mac", check=True)
    dotnet = engine / "Binaries/ThirdParty/DotNet/8.0.300" / f"mac-{arch}/dotnet"
    require(dotnet.is_file(), f"UE did not provide the bundled native .NET SDK at {dotnet}.")
    os.environ["DOTNET_ROOT"] = str(dotnet.parent)
    os.environ["PATH"] = os.pathsep.join((str(dotnet.parent), os.environ["PATH"]))
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as output:
        output.write(f"{dotnet.parent}\n")
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
        output.write(f"DOTNET_ROOT={dotnet.parent}\n")

    # Build the stock UAT checkout with the patched ImageMagick dependency.
    programs = engine / "Source/Programs/AutomationTool"
    for project in programs.rglob("*.csproj"):
        content = project.read_text(encoding="utf-8")
        updated = re.sub(r'(Include="Magick\.NET-Q16-HDRI-AnyCPU" Version=")[^"]+', r'\g<1>14.17.2', content)
        if updated != content:
            project.write_text(updated, encoding="utf-8")
    subprocess.run(["bash", batch_files / "BuildUAT.sh", "quiet"], cwd=root, check=True)

    ubt = engine / "Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.dll"
    for target in ("UnrealPak", "ShaderCompileWorker"):
        if not (engine / "Binaries/Mac" / target).is_file():
            subprocess.run([dotnet, ubt, target, "Mac", "Development", f"-Architecture={arch}",
                            "-NoUBA", "-NoUBALocal", "-MaxParallelActions=3"], cwd=engine / "Source", check=True)


if __name__ == "__main__":
    command, directory, architecture = sys.argv[1:]
    path = Path(directory).resolve()
    if command == "download":
        download(path / "engine-inputs", architecture)
    elif command == "provision":
        provision(path, architecture)
    else:
        raise SystemExit(f"Unknown command {command}")
