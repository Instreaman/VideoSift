"""Collect license evidence from the exact crates and NuGet packages used in the candidate."""

import argparse
import base64
import hashlib
import json
import shutil
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = "x86_64-pc-windows-msvc"
RUNTIME = "microsoft.netcore.app.runtime.win-x64"
RUNTIME_VERSION = "10.0.15"
RUNTIME_HASH = (
    "MEGAkRGHrAXYA2t/Lo0mDxH+/O5NLqgWTcVh70iOZJTpoOCL/jKfOgDqYoDi3W9WcnviL4DhMl+5lWC8cxttSw=="
)


def output(*cmd):
    return subprocess.check_output(cmd, encoding="utf-8").strip()


def copy_notices(src, dest):
    copied = []
    for f in sorted(src.rglob("*")):
        name = f.name.lower()
        if (
            any(word in name for word in ("license", "licence", "copying", "copyright", "notice"))
            and f.is_file()
            and (
                name.startswith(("license", "licence", "copying"))
                or f.suffix.lower() in {"", ".md", ".txt", ".html"}
            )
        ):
            target = dest / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
            copied.append(f.relative_to(src).as_posix())
    return copied


def rust(dest):
    graph = output(
        "cargo",
        "tree",
        "-p",
        "videosift-cli",
        "--locked",
        "--target",
        TARGET,
        "-e",
        "normal,build",
        "--prefix",
        "none",
        "--format",
        "{p}",
    )
    used = {tuple(line.split()[:2]) for line in graph.splitlines()}
    metadata = json.loads(
        output(
            "cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", TARGET
        )
    )
    records = []
    for p in metadata["packages"]:
        if (p["name"], "v" + p["version"]) not in used or p["source"] is None:
            continue
        src = Path(p["manifest_path"]).parent
        folder = dest / (p["name"] + "-" + p["version"])
        files = copy_notices(src, folder)
        if p["license_file"]:
            target = folder / "DECLARED-LICENSE"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / p["license_file"], target)
            files.append(target.name)
        if not (p["license"] or files):
            raise ValueError(f"Missing Rust license for {p['name']}")
        if not files and p["name"] not in {"vsimd", "uuid-simd"}:
            raise ValueError(f"Add upstream license texts for {p['name']}")
        records.append(
            {"name": p["name"], "version": p["version"], "license": p["license"], "files": files}
        )
    std = Path(output("rustc", "--print", "sysroot")) / "share/doc/rust"
    (dest / "rust-std").mkdir()
    shutil.copyfile(std / "COPYRIGHT-library.html", dest / "rust-std/COPYRIGHT-library.html")
    shutil.copytree(std / "licenses", dest / "rust-std/licenses")
    return records


def nuget(desktop, dest):
    assets = json.loads(Path("desktop/VideoSift.Desktop/obj/project.assets.json").read_bytes())
    cache = [Path(p) for p in assets["packageFolders"]]
    lock = json.loads((HERE / "packages.win-x64.lock.json").read_bytes())
    hashes = {
        (name.lower(), p["resolved"]): p["contentHash"]
        for group in lock["dependencies"].values()
        for name, p in group.items()
    }
    deps = json.loads((desktop / "VideoSift.Desktop.deps.json").read_bytes())["libraries"]
    records = []
    for identity, lib in deps.items():
        if lib["type"] == "project":
            continue
        name, version = identity.lower().removeprefix("runtimepack.").split("/")
        src = next(p / name / version for p in cache if (p / name / version).is_dir())
        with next(src.glob("*.nupkg")).open("rb") as package:
            digest = base64.b64encode(hashlib.file_digest(package, "sha512").digest()).decode()
        # NuGet's lock hashes exclude the repository signature. Its archive
        # sidecar covers the signed .nupkg bytes. The SDK runtime pack is pinned separately.
        if name == RUNTIME:
            matches_lock = version == RUNTIME_VERSION and digest == RUNTIME_HASH
        else:
            normalized = json.loads((src / ".nupkg.metadata").read_bytes())["contentHash"]
            matches_lock = normalized == hashes[name, version]
        if not matches_lock or digest != next(src.glob("*.nupkg.sha512")).read_text().strip():
            raise ValueError(f"Unexpected NuGet package bytes: {identity}")
        meta = ET.parse(next(src.glob("*.nuspec"))).find("{*}metadata")
        license_node = meta.find("{*}license")
        folder = dest / (name + "-" + version)
        files = copy_notices(src, folder)
        if license_node is None:
            raise ValueError(f"Missing NuGet license for {identity}")
        if license_node.get("type") == "file" and license_node.text not in files:
            raise ValueError(f"Missing package license file for {identity}")
        records.append(
            {
                "name": name,
                "version": version,
                "license": license_node.text,
                "copyright": meta.findtext("{*}copyright"),
                "files": files,
            }
        )
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    args = parser.parse_args()
    dest = args.payload / "notices"
    dest.mkdir()
    records = {
        "rust": rust(dest / "rust"),
        "nuget": nuget(args.payload / "desktop", dest / "nuget"),
    }
    # Some NuGet packages provide an SPDX expression only. Include upstream notices
    # at the exact repository revisions recorded in their nuspec metadata.
    sources = json.loads((HERE / "notices.sources.json").read_bytes())
    for source in sources:
        url = source["url"]
        with urllib.request.urlopen(url, timeout=40) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ValueError("Third-party notice hash mismatch")
        target = dest / "upstream" / source["project"] / url.rsplit("/", 1)[-1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    records["supplemental_notices"] = sources
    (dest / "inventory.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"License inventory: {len(records['rust'])} crates, {len(records['nuget'])} .NET packages"
    )


if __name__ == "__main__":
    main()
