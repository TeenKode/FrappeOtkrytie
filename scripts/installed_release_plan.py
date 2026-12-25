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
    "0.1.0.dev5": (
        "0.1.0.dev4",
        "2109a99826ea5eb22dd787e3509dc8c4b2a733b5",
        "573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a",
    ),
    "0.1.0.dev6": (
        "0.1.0.dev5",
        "c7981179d56f1eb3f5b3730c12c0384cb96ab254",
        "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3",
    ),
    "0.1.0.dev7": (
        "0.1.0.dev6",
        "ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac",
        "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6",
    ),
    "0.1.0.dev8": (
        "0.1.0.dev7",
        "9d009bce31208b969a937208d8e5215c71687940",
        "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd",
    ),
    "0.1.0.dev9": (
        "0.1.0.dev8",
        "3cb2490749deefb2d47d517be7568e19b3893a5d",
        "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070",
    ),
    "0.1.0.dev10": (
        "0.1.0.dev9",
        "c8cf3b1ff28f6910bd11ee7fd55ad8e76bd97c36",
        "0be5927318fdaee683d95e10897e34b6980816e58c3cadefb0a9e7e4287f3b01",
    ),
}
SOURCE_ARCHIVES = {
    "0.1.0.dev3": "41f7d65222083095d5d7e02cd7e6b4c44bdc0a3a6915db084ff1cc038e3d8fee",
    "0.1.0.dev4": "814c7505bf3006dae3a6c838504f7a20b09c14b2475b60e76329044a0ccaa1fe",
    "0.1.0.dev5": "f87857c0cbb90b6fab3e14af3a16c22df57a31f5a278de91ed0e2324aad5868c",
    "0.1.0.dev6": "0fcc25e33f8c5a4e2ad33a8b1419da83ba8974a1bb69e5edd60a32b13945495c",
    "0.1.0.dev7": "a45d1df997121030e835e9be8cc7dcec5de36c291a0be71d01704806b9bf63f8",
    "0.1.0.dev8": "d88664d3d198cff01e5b587ddf39547788144f2043ed2d56cacab707d305eff2",
    "0.1.0.dev9": "efeb7bb4f7c69e8f2f735f0ef4b3a5f71f6cf7024aa50ecbcbd7ab14c74082b6",
}
CHECKSUM_MANIFESTS = {
    "0.1.0.dev8": "3a635dcd523bd897f90a27be3944d369d980661e146dfcc2b87a98ce37106470",
    "0.1.0.dev9": "914cbcb399b285301d78d3077f740d56b79fa7307d6edcafca48751accc7e024",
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
    if version in CHECKSUM_MANIFESTS:
        plan["checksum_manifest_sha256"] = CHECKSUM_MANIFESTS[version]
    return plan


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: installed_release_plan.py CANDIDATE_VERSION")
    try:
        print(json.dumps(previous_release(sys.argv[1]), sort_keys=True))
    except ValueError as error:
        raise SystemExit(str(error)) from None
