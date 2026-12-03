# Copyright (c) 2026 Nelaric Contributors
"""Install Epic's UE 5.6.1 macOS offline package on a native test runner."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

VERSION = (5, 6, 1)
INSTALLATION_ROOT = Path("/Users/Shared/Epic Games")
INSTALLER = "FullInstall_OnMac.pkg"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native(arch):
    machine = {"x64": "x86_64", "arm64": "arm64"}[arch]
    require(sys.platform == "darwin" and platform.machine() == machine, f"Expected a native {machine} macOS runner.")
    return machine


def is_https_download(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname is not None and parts.username is None and parts.password is None


class InstallerRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, stream, code, message, headers, new_url):
        require(is_https_download(new_url), "The Epic installer download redirected outside HTTPS.")
        return super().redirect_request(request, stream, code, message, headers, new_url)


def download(url, destination):
    require(is_https_download(url),
            "Configure EPIC_UE_MAC_INSTALLER_URL with access to Epic's UE 5.6.1 FullInstall_OnMac.pkg.")
    digest = hashlib.sha256()
    try:
        with build_opener(InstallerRedirect()).open(url, timeout=90) as response:
            first = response.read(4)
            require(first == b"xar!", f"Epic did not return the macOS installer {INSTALLER}.")
            length = response.headers.get("Content-Length")
            if length:
                free = shutil.disk_usage(destination.parent).free
                require(int(length) <= free, f"Epic installer download requires {length} bytes. Runner has {free}.")
            with destination.open("xb") as output:
                output.write(first)
                digest.update(first)
                while block := response.read(1 << 20):
                    output.write(block)
                    digest.update(block)
    except HTTPError as error:
        raise ValueError(f"Epic installer download returned HTTP {error.code}.") from None
    except OSError as error:
        raise ValueError(f"Epic installer download failed ({type(error).__name__}).") from None
    print(f"{INSTALLER} SHA-256 {digest.hexdigest()}", flush=True)


def install(package):
    signature = subprocess.check_output(["pkgutil", "--check-signature", package], text=True,
                                        env={**os.environ, "LC_ALL": "C"})
    require(re.search(r"(?m)^\s*1\.\s+Developer ID Installer:\s+Epic Games, Inc\.\s+\([A-Z0-9]{10}\)\s*$", signature),
            "The macOS package needs a trusted Epic Games Developer ID Installer signature.")
    print(f"Free disk before installation: {shutil.disk_usage(package.parent).free} bytes.", flush=True)
    subprocess.run(["sudo", "/usr/sbin/installer", "-pkg", package, "-target", "/"], check=True)


def installed_engine():
    matches = []
    for installation in INSTALLATION_ROOT.glob("UE_*_SI"):
        version_file = installation / "Engine/Build/Build.version"
        if version_file.is_file():
            version = json.loads(version_file.read_text(encoding="utf-8"))
            if tuple(version[key] for key in ("MajorVersion", "MinorVersion", "PatchVersion")) == VERSION:
                matches.append(installation)
    require(len(matches) == 1, f"Expected one Epic UE 5.6.1 installation under {INSTALLATION_ROOT}.")
    return matches[0]


def provision(work, arch):
    machine = native(arch)
    url = os.environ.pop("EPIC_UE_MAC_INSTALLER_URL", "")
    work.mkdir(parents=True, exist_ok=True)
    package = work / INSTALLER
    download(url, package)
    install(package)
    package.unlink()

    installation = installed_engine()
    subprocess.run(["sudo", "chown", "-R", str(os.getuid()), installation], check=True)
    engine = installation / "Engine"
    editor = engine / "Binaries/Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor"
    architectures = subprocess.check_output(["lipo", "-archs", editor], text=True).split()
    require(machine in architectures, f"The installed Epic Editor lacks the native {machine} slice.")
    for tool in ("Binaries/DotNET/AutomationTool/AutomationTool.dll", "Binaries/Mac/UnrealPak",
                 "Binaries/Mac/ShaderCompileWorker"):
        require((engine / tool).is_file(), f"The official UE installation is missing {tool}.")
    subprocess.run(["xcrun", "--sdk", "macosx", "--find", "metal"], check=True)

    dotnet = sorted((engine / "Binaries/ThirdParty/DotNet").glob(f"*/mac-{arch}/dotnet"))
    require(dotnet, f"The Epic installation has no bundled .NET SDK for {arch}.")
    dotnet_root = dotnet[-1].parent
    (work / "UE").symlink_to(installation, target_is_directory=True)
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as output:
        output.write(f"{dotnet_root}\n")
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
        output.write(f"DOTNET_ROOT={dotnet_root}\n")
    print(f"Installed official UE 5.6.1 for Mac/{arch} at {installation}.", flush=True)


if __name__ == "__main__":
    directory, architecture = sys.argv[1:]
    provision(Path(directory).resolve(), architecture)
