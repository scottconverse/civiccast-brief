"""Copy FFmpeg binaries and their non-system dylib closure into an app.

Homebrew executables must not retain dependencies on the builder's Cellar.
Each rewritten reference is relative to its copied loader; no global library
search settings or system security settings are changed.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def bundle(destination: Path, programs: list[Path]) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    libraries = destination / "lib"
    libraries.mkdir(exist_ok=True)
    copied: dict[Path, Path] = {}
    names: dict[str, Path] = {}

    def copy(source: Path, target: Path) -> None:
        source = source.resolve(strict=True)
        if source in copied:
            return
        if target.name in names and names[target.name] != source:
            raise RuntimeError(f"Conflicting library basename: {target.name}")
        names[target.name] = source
        copied[source] = target
        shutil.copy2(source, target)
        target.chmod(target.stat().st_mode | 0o200)
        deps = subprocess.check_output(["otool", "-L", str(source)], text=True)
        for line in deps.splitlines()[1:]:
            dep = line.strip().split(" (", 1)[0]
            if dep.startswith(("/usr/lib/", "/System/Library/")):
                continue
            dependency = Path(dep)
            if dep.startswith("@loader_path/"):
                dependency = source.parent / dep.removeprefix("@loader_path/")
            if not dependency.is_absolute():
                raise RuntimeError(f"Unresolved dependency {dep} in {source}")
            resolved = dependency.resolve(strict=True)
            if resolved == source:
                continue  # a dylib's own install id
            copy(resolved, libraries / dependency.name)
            relative = ("@loader_path/" if target.parent == libraries else
                        "@loader_path/lib/") + copied[resolved].name
            subprocess.run(["install_name_tool", "-change", dep, relative, str(target)],
                           check=True)
        if target.parent == libraries:
            subprocess.run(["install_name_tool", "-id", f"@loader_path/{target.name}",
                            str(target)], check=True)

    for program in programs:
        copy(program, destination / program.name)


if __name__ == "__main__":
    bundle(Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]])
