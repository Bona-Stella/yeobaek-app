"""Inspect each saved image layer, including files hidden by later layers."""

import json
import re
import sys
import tarfile
from pathlib import PurePosixPath

APP_FILES = re.compile(
    r"(?:requirements\.txt|app/[a-z_]+\.py|app/deployment\.json|app/migrations/(?:(?:auth|reader)/)?\d{3}\.sql|"
    r"app/templates/[a-z-]+\.html|app/static/[a-z-]+\.(?:js|css|webmanifest)|"
    r"app/static/icons/yeobaek-(?:180|192|512|maskable-512|1024)\.png|"
    r"app/static/fonts/noto-(?:sans|serif)-kr-(?:400\.woff2|OFL\.txt))"
)
RUNTIME_DIRS = {"data", "novels", "custom", "backups", "secrets"}
PRIVATE_FILE = re.compile(
    r"\.env(?:\..*)?|id_(?:rsa|dsa|ecdsa|ed25519)|.*\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?|"
    r".*\.(?:key|pfx|p12)"
)
SQLITE_HEADER = b"SQLite format 3\x00"


def reject(reason):
    # Do not print filenames or file contents from a rejected image in public logs.
    raise SystemExit(f"Image rejected: {reason}")


def inspect_layer(layer_file):
    with tarfile.open(fileobj=layer_file, mode="r|*") as layer:
        for member in layer:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                reject("invalid layer path")
            if not path.parts:
                continue
            if path.parts[0] in RUNTIME_DIRS or PRIVATE_FILE.fullmatch(path.name.lower()):
                reject("runtime data or credential filename in a layer")
            if path.parts[:2] != ("srv", "reader") or member.isdir():
                continue
            relative = path.relative_to("srv/reader").as_posix()
            if not member.isfile() or not APP_FILES.fullmatch(relative):
                reject("unexpected file in the application directory")
            with layer.extractfile(member) as content:
                if content.read(len(SQLITE_HEADER)) == SQLITE_HEADER:
                    reject("SQLite content in an application layer")


def verify(archive_path):
    with tarfile.open(archive_path, "r:*") as archive:
        images = json.load(archive.extractfile("manifest.json"))
        if len(images) != 1:
            reject("expected one image")
        image = images[0]
        info = json.load(archive.extractfile(image["Config"]))
        if (info.get("os"), info.get("architecture"), info["config"].get("User")) != (
            "linux", "amd64", "1000:1000"
        ):
            reject("expected Linux AMD64 and the non-root default user")
        for layer in image["Layers"]:
            with archive.extractfile(layer) as layer_file:
                inspect_layer(layer_file)
    print("All image layers passed the runtime data and application file checks.")


if __name__ == "__main__":
    verify(sys.argv[1])
