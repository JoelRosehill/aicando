"""Create a shareable portable ZIP without local credentials."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent.parent
source = root / "dist" / "AICanDo"
output = root / "releases" / "AICanDo-win-x64.zip"
if not (source / "AICanDo.exe").exists():
    raise SystemExit("Build the client with PyInstaller first")
output.parent.mkdir(exist_ok=True)
with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=6) as archive:
    for path in source.rglob("*"):
        if path.is_file() and path.name != "config.json":
            archive.write(path, Path("AICanDo") / path.relative_to(source))
    archive.write(root / "client" / "config.example.json", "AICanDo/config.json")
print(output)

