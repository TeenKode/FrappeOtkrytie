"""Run read-only inside a candidate image without invoking its entrypoint or application."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def classify_byte_prefix(fd):
    header = fd.read(64)
    data = header[:4]
    if data == b"\x7fELF":
        return "ELF"
    if data == b"\x00asm":
        return "wasm"
    if data.startswith(b"MZ") and len(header) == 64:
        pe_offset = int.from_bytes(header[60:64], "little")
        if pe_offset >= 64:
            fd.seek(pe_offset)
            if fd.read(4) == b"PE\0\0":
                return "PE"
    return None


# Intentionally limited: Linux platform runtime files, not recursively installed libraries
# outside these roots or archive members such as compressed prebuilt WebAssembly.
roots = ("/usr/local/bin", "/usr/local/lib", "/home/frappe/.nvm", "/home/frappe/frappe-bench/apps",
         "/home/frappe/frappe-bench/env", "/home/frappe/frappe-bench/assets")
if __name__ == "__main__":
    image, revision = sys.argv[1:3]
    rows = []
    for root in roots:
        for parent, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if d not in {".git", "__pycache__"}]
            for name in files:
                path = Path(parent, name)
                if path.is_symlink():
                    continue
                if not ("/bin/" in str(path) or re.search(r"\.so(?:\.[^/]+)?$|\.(?:node|wasm|dll|exe|dylib|pyd)$", name)):
                    continue
                with path.open("rb") as fd:
                    kind = classify_byte_prefix(fd)
                    if kind is not None:
                        fd.seek(0)
                        rows.append({"path": path.as_posix(), "kind": kind, "size": path.stat().st_size,
                                     "sha256": hashlib.file_digest(fd, "sha256").hexdigest()})
    print(json.dumps({"identity": {"image_config_id": image, "revision": revision},
                      "files": sorted(rows, key=lambda x: x["path"])}, sort_keys=True))
