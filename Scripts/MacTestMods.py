# Copyright (c) 2026 Nelaric Contributors
"""Cook the three native TestSuite fixtures, sign their Mac packages and run their Game tests."""

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

REPO = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO / "framework"
SUITE = FRAMEWORK / "TestSuite"
PACKAGING = FRAMEWORK / "ModRuntime/Packaging"
sys.path.insert(0, str(PACKAGING))

from Service import manifest, write_package
from Submit import encode, frame, hash_file, read_json, require, transfer

CASES = {
    "ModA": "Hook/ModAPreInput.py",
    "ModB": "Event/ModBWorldEvents.py",
    "ModC": "Hook/ModCPostCommit.py",
}
ARCHITECTURES = {"x64": "x86_64", "arm64": "arm64"}
MAX_ASSET_BYTES = 100_000_000
RELEASE = "testsuite-pak-1"


def write_json(path, data):
    path.write_bytes(encode(data))


def run(command, cwd=FRAMEWORK, **options):
    return subprocess.run(command, cwd=cwd, check=True, **options)


def prepare(work, arch, key):
    from PrepareMacEngine import native

    native(arch)
    require(re.fullmatch(r"[0-9a-f]{64}", key), "Configure the Mac test publisher public key.")
    engine = work / "UE/Engine"
    run(["sh", "Setup.sh", "--jobs", "4"])
    run([sys.executable, "Setup/ConfigureTestSuite.py"])
    tools = SUITE / "Plugins/ModRuntime/Tools/build"
    mbt = tools / "ModBuildTool/ModBuildTool"
    mdt = tools / "ModSDKTool/ModSDKTool"
    project = SUITE / "TestSuite.uproject"
    run([mdt, "build-development", "--engine", engine, "--project", project])
    result = read_json(SUITE / "Saved/ModTools/DevelopmentKit/Result.json")
    require(result["status"] == "Built", "The native TestSuite SDK did not build.")
    config = {
        "targets": [f"Mac-{arch}"],
        "project": str(project),
        "engine": str(engine),
        "bundle": result["bundle"],
        "mbt": str(mbt),
        "mdt": str(mdt),
        "editorTarget": "TestSuiteEditor",
        "gameTarget": "TestSuite",
        "configuration": "Development",
        "backend": "Pak",
        "release": RELEASE,
        "buildPublicKey": key,
    }
    write_json(work / "Worker.json", config)
    run([sys.executable, PACKAGING / "Worker.py", "prepare", work / "Worker.json", work / "nodes"],
        cwd=work)


def stage_payloads(work, arch):
    target = f"Mac-{arch}"
    kit = work / "nodes" / target / "Kit"
    release = read_json(kit / "GameRelease.json")
    contract = read_json(kit / "SdkContract.json")
    require(release["targetArchitecture"] == arch, f"{target} produced a different Game architecture.")
    signature_by_id = {entry["id"]: entry["signatureHash"] for entry in contract["extensions"]}
    outgoing = work / "payloads"
    outgoing.mkdir()
    write_json(outgoing / "GameRelease.json", release)
    mod_root = SUITE / "TestMods/Source"
    declarations = {}
    for name in CASES:
        extensions = read_json(mod_root / name / "Extensions.json")
        for entry in extensions["contracts"]:
            entry["signature"] = signature_by_id[entry["id"]]
        mod = {
            "pluginName": name, "version": "1.0.0", "lifecycleClasses": [], "extensions": extensions,
            "engineVersion": release["engineVersion"],
        }
        sources = {
            "Content/BP_CookMarker.uasset": REPO / "Fixtures" / name / "BP_CookMarker.uasset",
            f"Native/{name}.cpp": mod_root / name / f"{name}.cpp",
        }
        files = [{"path": relative, "size": path.stat().st_size, "sha256": hash_file(path)}
                 for relative, path in sources.items()]
        logical = manifest(mod, files, contract)
        declarations[name] = logical
        request = work / f"{name}.request"
        with request.open("xb") as output:
            frame(output, {"target": target, "release": release, "manifest": logical, "files": files})
            for file in files:
                with sources[file["path"]].open("rb") as stream:
                    require(transfer(stream, output, file["size"]) == file["sha256"] and not stream.read(1),
                            f"Test Mod source changed during the snapshot for {name}.")
        payload = outgoing / f"{name}.payload"
        with request.open("rb") as stream, payload.open("xb") as output:
            run([sys.executable, PACKAGING / "Worker.py", "serve", work / "nodes"],
                stdin=stream, stdout=output)
        require(0 < payload.stat().st_size < MAX_ASSET_BYTES, f"Invalid {target} payload size for {name}.")
        print(f"Cooked and inspected {target} {name}.", flush=True)
    write_json(outgoing / "Manifests.json", declarations)


def artifact_names(prefix):
    return f"{prefix}-{os.environ['GITHUB_RUN_ATTEMPT']}"


def api(path, **options):
    return run(["gh", "api", path], cwd=REPO, **options)


def fetch(prefix, destination, expected, timeout=150 * 60):
    """Keep the Game stage on the native runner while the verified payloads are assembled."""
    name = artifact_names(prefix)
    repository = os.environ["GITHUB_REPOSITORY"]
    run_id = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    workflow = f"repos/{repository}/actions/runs/{run_id}"
    end = time.monotonic() + timeout
    print(f"Waiting for {name}.", flush=True)
    while time.monotonic() < end:
        result = api(f"{workflow}/artifacts?name={name}", stdout=subprocess.PIPE)
        artifacts = [entry for entry in json.loads(result.stdout)["artifacts"]
                     if entry["name"] == name and not entry["expired"]]
        if artifacts:
            require(len(artifacts) == 1, f"Ambiguous artifact {name}.")
            artifact = artifacts[0]
            with tempfile.TemporaryFile() as stream:
                api(f"repos/{repository}/actions/artifacts/{artifact['id']}/zip", stdout=stream)
                stream.seek(0)
                with ZipFile(stream) as archive:
                    require(
                        set(archive.namelist()) == set(expected)
                        and all(0 < entry.file_size <= MAX_ASSET_BYTES for entry in archive.infolist()),
                        f"Unexpected files or size in {name}.",
                    )
                    destination.mkdir(parents=True, exist_ok=True)
                    for filename in expected:
                        with archive.open(filename) as source, (destination / filename).open("xb") as output:
                            shutil.copyfileobj(source, output)
            return
        result = api(f"{workflow}/attempts/{attempt}/jobs", stdout=subprocess.PIPE)
        failures = [job["name"] for job in json.loads(result.stdout)["jobs"]
                    if job["conclusion"] in {"failure", "cancelled", "timed_out"}]
        require(not failures, f"Could not receive {name}. Failed jobs: {', '.join(failures)}")
        time.sleep(20)
    raise TimeoutError(f"Timed out waiting for {name}.")


def assemble(work):
    from Service import public_key

    signing_key = os.environ.pop("MAC_TEST_PUBLISHER_KEY")
    inputs = work / "payloads"
    output = work / "candidates"
    expected = ["GameRelease.json", "Manifests.json", *(f"{name}.payload" for name in CASES)]
    for arch in ARCHITECTURES:
        fetch(f"mac-payloads-{arch}", inputs / arch, expected)
    key = work / "test-publisher.pem"
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as output_key:
        output_key.write(signing_key)
    try:
        require(public_key(key) == os.environ["MAC_TEST_PUBLISHER_PUBLIC_KEY"], "The test signing key does not match.")
        releases = {f"Mac-{arch}": read_json(inputs / arch / "GameRelease.json") for arch in ARCHITECTURES}
        declarations = read_json(inputs / "x64/Manifests.json")
        require(declarations == read_json(inputs / "arm64/Manifests.json") and set(declarations) == CASES.keys(),
                "The two Mac workers built different test Mod sources or contracts.")
        catalog = {"packageKind": "macos", "key": key, "releases": releases}
        with tempfile.TemporaryDirectory(dir=work) as temporary:
            pending = Path(temporary) / "candidates"
            pending.mkdir()
            checksums = []
            for name in CASES:
                candidate = pending / f"{name}-1.0.0-macos.mod"
                with candidate.open("x+b") as result:
                    size, checksum = write_package(
                        catalog, declarations[name], lambda target: (inputs / target[4:] / f"{name}.payload").open("rb"),
                        Path(temporary), result)
                require(size < MAX_ASSET_BYTES, f"{candidate.name} exceeds the 100 MB release limit.")
                checksums.append(f"{checksum}  {candidate.name}\n")
            (pending / "SHA256SUMS").write_text("".join(checksums), encoding="ascii")
            pending.rename(output)
    finally:
        key.unlink(missing_ok=True)


def verify(work, arch):
    from PrepareMacEngine import native

    machine = native(arch)
    sys.path.insert(0, str(SUITE))
    from Source.Infrastructure.Python.TestRunner import run_with_preparation

    files = {name: f"{name}-1.0.0-macos.mod" for name in CASES}
    packages = work / "candidates"
    fetch("mac-candidates", packages, ["SHA256SUMS", *files.values()], timeout=45 * 60)
    os.environ.pop("GH_TOKEN", None)
    checksum_file = (packages / "SHA256SUMS").read_text(encoding="ascii")
    checksums = dict(line.split("  ", 1)[::-1] for line in checksum_file.splitlines())
    require(set(checksums) == set(files.values()), "Unexpected Mac package digest catalog.")

    node = work / "nodes" / f"Mac-{arch}"
    stage = node / "Stage"
    sidecars = list(stage.rglob("ModRuntimeRelease.json"))
    require(len(sidecars) == 1, f"Expected one cooked Mac Game release in {stage}.")
    sidecar = sidecars[0]
    release = read_json(sidecar)
    registry = node / "Kit/Releases" / release["baseReleaseVersion"] / "Mac/AssetRegistry.bin"
    require(
        release == read_json(node / "Kit/GameRelease.json") and release["targetPlatform"] == "Mac"
        and release["targetArchitecture"] == arch and release["backend"] == "Pak"
        and hash_file(registry) == release["baseRegistrySha256"],
        "The packaged TestSuite Game and its base Asset Registry differ from the worker release.",
    )
    contents = sidecar.parent.parent
    app = contents.parent
    with (contents / "Info.plist").open("rb") as info:
        executable = contents / "MacOS" / plistlib.load(info)["CFBundleExecutable"]
    require(subprocess.check_output(["lipo", "-archs", executable], text=True).split() == [machine],
            "The staged TestSuite executable does not match the runner.")
    run(["codesign", "--force", "--sign", "-", app])
    run(["codesign", "--verify", "--strict", app])

    fixtures = SUITE / "TestMods/Packages/Mac" / arch / "Mods"
    fixtures.mkdir(parents=True)
    for mod, filename in files.items():
        require(hash_file(packages / filename) == checksums[filename], f"{filename} failed digest verification.")
        shutil.copyfile(packages / filename, fixtures / f"{mod}.mod")

    with tempfile.TemporaryDirectory(dir=work) as temporary:
        ready = Path(temporary)
        (ready / "PackagedGame.ready").touch()
        (ready / "packaged-executable.txt").write_text(str(executable), encoding="utf-8")
        environment = {
            **os.environ,
            "UMF_TEST_TARGET": "Game",
            "UMF_TESTSUITE_ROOT": str(SUITE),
            "UMF_UBT_PLATFORM": "Mac",
            "UMF_UBT_ARCHITECTURE": arch,
            "_UMF_TEST_RUN": str(ready),
            "PYTHONPATH": str(SUITE),
        }
        for mod, relative in CASES.items():
            script = SUITE / "Source/FunctionalTests/Game/TestScripts" / relative
            reason, not_run, stdout, stderr, seconds = run_with_preparation(script, environment, timeout=450)
            require(not reason and not not_run, f"Mac/{arch} {mod}: {reason}\n{stdout}\n{stderr}")
            print(f"Mac/{arch} {mod}: Passed ({seconds:.1f}s)", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("build", "assemble", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("architecture", choices=ARCHITECTURES, nargs="?")
    args = parser.parse_args()
    work = args.directory.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if args.step == "build":
        prepare(work, args.architecture, os.environ["MAC_TEST_PUBLISHER_PUBLIC_KEY"])
        stage_payloads(work, args.architecture)
    elif args.step == "assemble":
        assemble(work)
    else:
        verify(work, args.architecture)


if __name__ == "__main__":
    main()
