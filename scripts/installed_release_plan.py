"""Exact published input for the disposable installed-app upgrade canary."""
import json
import sys

# Inputs independently retrieved and checked against the immutable releases.
# This selects a fixture, never a release approval or an update on a live site.
PREVIOUS = {
    "0.1.0.dev2": (
        "0.1.0.dev1",
        "465ec7a97960112ea3d84f97c14aa71040831543",
        "b4dc1cfa98c94fc95c54cad8b5295fb06dfae9d2d5f9b27a2df10d18c10c01d5",
    ),
    "0.1.0.dev3": (
        "0.1.0.dev2",
        "84c93dd4b2f06a7da1904b062c5138862ce4f0b9",
        "5c49012ebb5a0afc1a2b11c49e9b89941ec7ab5025a6f646f8da35b8486b081b",
    ),
    "0.1.0.dev4": (
        "0.1.0.dev3",
        "3a3221caf5ec2ee700d2ec531ac51c7524c98402",
        "b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728",
    ),
}
SOURCE_ARCHIVES = {
    "0.1.0.dev3": "41f7d65222083095d5d7e02cd7e6b4c44bdc0a3a6915db084ff1cc038e3d8fee",
}


def previous_release(candidate):
    try:
        version, revision, sha256 = PREVIOUS[candidate]
    except KeyError:
        raise ValueError(f"No reviewed installed upgrade fixture for version {candidate!r}") from None
    plan = {
        "candidate_version": candidate,
        "previous_version": version,
        "tag": "app-v" + version.replace(".dev", "-dev."),
        "source_revision": revision,
        "wheel": f"otkrytie-{version}-py3-none-any.whl",
        "wheel_sha256": sha256,
    }

    if version in SOURCE_ARCHIVES:
        plan.update(source_archive=f"otkrytie-{version}.tar.gz", source_archive_sha256=SOURCE_ARCHIVES[version])
    return plan


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: installed_release_plan.py CANDIDATE_VERSION")
    try:
        print(json.dumps(previous_release(sys.argv[1]), sort_keys=True))
    except ValueError as error:
        raise SystemExit(str(error)) from None
