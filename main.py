#!/usr/bin/env python3
"""n94-8gb-5: create a patched iOS 5.x IPSW for the 8GB iPhone 4S.

Single-file production tool for iPhone4,1 builds 9A334 (5.0), 9A405/9A406
(5.0.1), 9B179 (5.1) and 9B206 (5.1.1).  Stock iOS 5 predates the 8GB model
and has no SystemPartitionPadding entry for it; this adds "8": 80 (Apple's
own 6.1.3 value) to Restore.plist, BuildManifest.plist and the restore
ramdisk's options.n94.plist, and patches iBoot/iBEC/kernelcache for the
late-4S single-CE PPN NAND (partition-table major 1 pool partitions),
then rebuilds the IPSW otherwise unchanged.

Use the output as the DRA v6 target IPSW in Legacy iOS Kit (see README).
This tool only creates/verifies the file; it never touches a device.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import plistlib
import shutil
import struct
import sys
import zipfile
from pathlib import Path

# Published 9A334 restore-ramdisk Img3 key/IV (The Apple Wiki).
# iOS 5 NAND fix for late iPhone 4S units (single-CE PPN NAND whose
# partition table is major version 1 with pool partitions, which 5.0
# iBoot/kernel misread -- storage keys never found, white-screen Recovery).
# Byte patches (offset, before, after) in the decrypted payloads, derived
# by running evi0s's ios5nandpatcher (GPL-3.0,
# https://github.com/evi0s/ios5nandpatcher) on each stock build's images.
# Kernelcache offsets are in the decompressed Mach-O. 9A334/9A405/9A406
# share one iBoot/iBEC; 9B179/9B206 share another.
IBOOT_A = [
    (0xfc, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "d0f8b82072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806c704702b540463146fff7e7ff02bd80b520465946fff7e1ffd4f8b81080bd0fb5fff7dbff84460fbdb0b502af04460d46606cd4f89810884720462946fff7cdff0546606cd4f89c1088472846b0bd"),
    (0x464c, "04", "01"),
    (0xc402, "d8f84800", "f3f78ffe"),
    (0xc468, "b0b502af", "f3f76fbe"),
    (0xc8a6, "d4f8b810a06c", "f3f743fc00bf"),
    (0xcd70, "32b10024044840f2", "022a05d3002403e0"),
    (0xd0ca, "d0f848c0", "f3f739f8"),
]
IBEC_A = [
    (0xfc, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "d0f8b82072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806c704702b540463146fff7e7ff02bd80b520465946fff7e1ffd4f8b81080bd0fb5fff7dbff84460fbdb0b502af04460d46606cd4f89810884720462946fff7cdff0546606cd4f89c1088472846b0bd"),
    (0x4578, "04", "01"),
    (0xc02a, "d8f84800", "f4f77bf8"),
    (0xc090, "b0b502af", "f4f75bb8"),
    (0xc4ce, "d4f8b810a06c", "f3f72ffe00bf"),
    (0xc998, "32b10024044840f2", "022a05d3002403e0"),
    (0xccf2, "d0f848c0", "f3f725fa"),
]
IBOOT_B = [
    (0x104, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "d0f8b82072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806c704702b540463146fff7e7ff02bd80b520465946fff7e1ffd4f8b81080bd0fb5fff7dbff84460fbdb0b502af04460d46606cd4f89810884720462946fff7cdff0546606cd4f89c1088472846b0bd"),
    (0x4666, "04", "01"),
    (0xda26, "d8f84800", "f2f781fb"),
    (0xda8c, "b0b502af", "f2f761bb"),
    (0xdeca, "d4f8b810a06c", "f2f735f900bf"),
    (0xe394, "32b10024044840f2", "022a05d3002403e0"),
    (0xe6ee, "d0f848c0", "f1f72bfd"),
]
IBEC_B = [
    (0x104, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "d0f8b82072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806c704702b540463146fff7e7ff02bd80b520465946fff7e1ffd4f8b81080bd0fb5fff7dbff84460fbdb0b502af04460d46606cd4f89810884720462946fff7cdff0546606cd4f89c1088472846b0bd"),
    (0x4592, "04", "01"),
    (0xd64e, "d8f84800", "f2f76dfd"),
    (0xd6b4, "b0b502af", "f2f74dbd"),
    (0xdaf2, "d4f8b810a06c", "f2f721fb00bf"),
    (0xdfbc, "32b10024044840f2", "022a05d3002403e0"),
    (0xe316, "d0f848c0", "f1f717ff"),
]
KERNEL_9A334 = [
    (0x5ec300, "0000000000000000", "022a01d201f098bf"),
    (0x5ec309, "0000000000", "2401f08fbf"),
    (0x5ec30f, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "bfd0f8842072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806d704701b540463146fff7e7ff014601bd04b5fff7e2ff064628462146bde8044010470fb5fff7d9ff84460fbd"),
    (0x5edac4, "806d7047", "fef724bc"),
    (0x5ee228, "32b10024", "fef76ab8"),
    (0x5eea38, "d8f85810", "fdf77efc"),
    (0x5eec2c, "ae6d9047", "fdf78bfb"),
    (0x5eee26, "d0f858c0", "fdf797fa"),
    (0x8d7400, "0000000000000000000000000000000000000000", "4b682bb9d2f854b070474b6803b9704702f014b9"),
    (0x8da554, "3dc6", "0ba4"),
    (0x8da564, "3dc6", "0ba4"),
    (0x8da578, "3dc6", "01a4"),
    (0xad7b93, "4e", "4d"),
    (0xad7b95, "6d654d617463683c2f6b65793e3c737472696e672049445245463d2231373132222f", "74636843617465676f72793c2f6b65793e3c737472696e673e413c2f737472696e67"),
]
KERNEL_9A405 = [
    (0x5ec300, "0000000000000000", "022a01d201f098bf"),
    (0x5ec309, "0000000000", "2401f08fbf"),
    (0x5ec30f, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "bfd0f8842072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806d704701b540463146fff7e7ff014601bd04b5fff7e2ff064628462146bde8044010470fb5fff7d9ff84460fbd"),
    (0x5edac4, "806d7047", "fef724bc"),
    (0x5ee228, "32b10024", "fef76ab8"),
    (0x5eea38, "d8f85810", "fdf77efc"),
    (0x5eec2c, "ae6d9047", "fdf78bfb"),
    (0x5eee26, "d0f858c0", "fdf797fa"),
    (0x8d6400, "0000000000000000000000000000000000000000", "4b682bb9d2f854b070474b6803b9704702f014b9"),
    (0x8d9554, "3db6", "0b94"),
    (0x8d9564, "3db6", "0b94"),
    (0x8d9578, "3db6", "0194"),
    (0xad6b93, "4e", "4d"),
    (0xad6b95, "6d654d617463683c2f6b65793e3c737472696e672049445245463d2231373132222f", "74636843617465676f72793c2f6b65793e3c737472696e673e413c2f737472696e67"),
]
KERNEL_9A406 = [
    (0x5ec300, "0000000000000000", "022a01d201f098bf"),
    (0x5ec309, "0000000000", "2401f08fbf"),
    (0x5ec30f, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "bfd0f8842072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806d704701b540463146fff7e7ff014601bd04b5fff7e2ff064628462146bde8044010470fb5fff7d9ff84460fbd"),
    (0x5edac4, "806d7047", "fef724bc"),
    (0x5ee228, "32b10024", "fef76ab8"),
    (0x5eea38, "d8f85810", "fdf77efc"),
    (0x5eec2c, "ae6d9047", "fdf78bfb"),
    (0x5eee26, "d0f858c0", "fdf797fa"),
    (0x8d6400, "0000000000000000000000000000000000000000", "4b682bb9d2f854b070474b6803b9704702f014b9"),
    (0x8d9554, "3db6", "0b94"),
    (0x8d9564, "3db6", "0b94"),
    (0x8d9578, "3db6", "0194"),
    (0xad6b93, "4e", "4d"),
    (0xad6b95, "6d654d617463683c2f6b65793e3c737472696e672049445245463d2231373132222f", "74636843617465676f72793c2f6b65793e3c737472696e673e413c2f737472696e67"),
]
KERNEL_9B179 = [
    (0x5df300, "0000000000000000", "022a01d201f090bf"),
    (0x5df309, "0000000000", "2401f087bf"),
    (0x5df30f, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "bfd0f8842072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806d704701b540463146fff7e7ff014601bd04b5fff7e2ff064628462146bde8044010470fb5fff7d9ff84460fbd"),
    (0x5e0ab4, "806d7047", "fef72cbc"),
    (0x5e1218, "32b10024", "fef772b8"),
    (0x5e1a28, "d8f85810", "fdf786fc"),
    (0x5e1c1c, "ae6d9047", "fdf793fb"),
    (0x5e1e16, "d0f858c0", "fdf79ffa"),
    (0x8de400, "0000000000000000000000000000000000000000", "4b682bb9d2f854b070474b6803b9704702f0b0b8"),
    (0x8e1484, "7535", "0b14"),
    (0x8e1494, "7535", "0b14"),
    (0x8e14a8, "7535", "0114"),
    (0xaed211, "4e", "4d"),
    (0xaed213, "6d654d617463683c2f6b65793e3c737472696e672049445245463d2231383638222f", "74636843617465676f72793c2f6b65793e3c737472696e673e413c2f737472696e67"),
]
KERNEL_9B206 = [
    (0x5df300, "0000000000000000", "022a01d201f090bf"),
    (0x5df309, "0000000000", "2401f087bf"),
    (0x5df30f, "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000", "bfd0f8842072b120290cd202eb0112d2f80c3413f0020f05d113f0080f02d0d2f804047047806d704701b540463146fff7e7ff014601bd04b5fff7e2ff064628462146bde8044010470fb5fff7d9ff84460fbd"),
    (0x5e0ab4, "806d7047", "fef72cbc"),
    (0x5e1218, "32b10024", "fef772b8"),
    (0x5e1a28, "d8f85810", "fdf786fc"),
    (0x5e1c1c, "ae6d9047", "fdf793fb"),
    (0x5e1e16, "d0f858c0", "fdf79ffa"),
    (0x8de400, "0000000000000000000000000000000000000000", "4b682bb9d2f854b070474b6803b9704702f0b0b8"),
    (0x8e1484, "7535", "0b14"),
    (0x8e1494, "7535", "0b14"),
    (0x8e14a8, "7535", "0114"),
    (0xaed28a, "4e", "4d"),
    (0xaed28c, "6d654d617463683c2f6b65793e3c737472696e672049445245463d2231393035222f", "74636843617465676f72793c2f6b65793e3c737472696e673e413c2f737472696e67"),
]

# Per-build keys (published, The Apple Wiki) and NAND patch tables.
# Ramdisk value None = Img3 DATA is unencrypted (9A406).
BUILDS = {
    "9A334": {
        "ramdisks": {"018-8012-343.dmg": (bytes.fromhex("6de13de0bb4d5a742bf3e50707edad9b9b6739c6e03986c760873070427d24c8"), bytes.fromhex("c35bb5d204d20f4d2e7475c0fb8c111a"))},
        "iboot_key": (bytes.fromhex("11c1381279f6d14fa428afa6ecb05db2008dee42710fffccb7d1823f95c5712e"), bytes.fromhex("8b9dcb253351b4caa4a4e2eb3a866b2b")),
        "ibec_key": (bytes.fromhex("7d0584f3d2e1e6a8f32de2614bc48263c1672dd8c52855664d2a86ee25b4b535"), bytes.fromhex("aa157c3b2535193287bca02e48cb602b")),
        "kernel_key": (bytes.fromhex("b0ac12f65eff43866bfe997b5758e3bcf76db1e2cf31a1c118cc01c8be8c041e"), bytes.fromhex("87920b1023053b1fdc45e50df3d001fc")),
        "iboot_patches": IBOOT_A, "ibec_patches": IBEC_A, "kernel_patches": KERNEL_9A334,
    },
    "9A405": {
        "ramdisks": {"038-3718-001.dmg": (bytes.fromhex("509ce2aed62965f88016f06fd07a29075d9e9ef8d9f8c1851d73b009644e256b"), bytes.fromhex("b59c87fd76ec8d91b5458c6c432ca56c")),
                      "038-3712-001.dmg": (bytes.fromhex("8cf8152ce23d75e0a23068eede85548d647e890d7fb355b7d78d2fed1ff74ef6"), bytes.fromhex("81a604631e577419e99b9b6d44e21bce"))},
        "iboot_key": (bytes.fromhex("6740c8353b45303b25a0a0ed19f4f999e5a068b5e5280054a74b9bcaedb11f0e"), bytes.fromhex("247b01c72b5dbc1806f2af56d5749e28")),
        "ibec_key": (bytes.fromhex("77d3ee6303477dc1bcdd4c164ea4ef2d5a543cbe3a83195cc3c9c1d90d9dda02"), bytes.fromhex("9f586d7b708fe7d2d83976014d9fba84")),
        "kernel_key": (bytes.fromhex("a9f30d0d73c4a100775224f2effdfeaa77f09ce7b169285b5414bae86130096c"), bytes.fromhex("e0aa065963c34279d4fabe0e750e5f07")),
        "iboot_patches": IBOOT_A, "ibec_patches": IBEC_A, "kernel_patches": KERNEL_9A405,
    },
    "9A406": {
        "ramdisks": {"038-3789-001.dmg": None, "038-3769-001.dmg": None},
        "iboot_key": (bytes.fromhex("6740c8353b45303b25a0a0ed19f4f999e5a068b5e5280054a74b9bcaedb11f0e"), bytes.fromhex("247b01c72b5dbc1806f2af56d5749e28")),
        "ibec_key": (bytes.fromhex("77d3ee6303477dc1bcdd4c164ea4ef2d5a543cbe3a83195cc3c9c1d90d9dda02"), bytes.fromhex("9f586d7b708fe7d2d83976014d9fba84")),
        "kernel_key": (bytes.fromhex("ed45eda61316a2bc6caf05317504f99d457df59740e098a99d08081810e376e6"), bytes.fromhex("0a22d254292cdfb584d8e1fdc92c45eb")),
        "iboot_patches": IBOOT_A, "ibec_patches": IBEC_A, "kernel_patches": KERNEL_9A406,
    },
    "9B179": {
        "ramdisks": {"038-4327-007.dmg": (bytes.fromhex("4912305df4a958099ffe70f7cee2c5eab7edd22241c248adf82c5370430acbb6"), bytes.fromhex("ccf0d4f3914ec914c4e38f11b010edbc")),
                      "038-4305-007.dmg": (bytes.fromhex("0c27b842343c2ab58580369d0abe1a2da2a319ab74c39b17e6f88113a90a8bd1"), bytes.fromhex("810abc70b9d4515a6e668cbf6b2724e9"))},
        "iboot_key": (bytes.fromhex("e96fbc5902029c97a8278f863ef09bad273c6cddca675739b83e84bf2d948a56"), bytes.fromhex("be165593144508c4aceb9cb9f00206c4")),
        "ibec_key": (bytes.fromhex("1e893d8c59fcb2042e2777f9db7dfc65b8801a1142cd56e5cdddc58ef95929da"), bytes.fromhex("fb7b6c119c1fef65bf604d26cae9eb70")),
        "kernel_key": (bytes.fromhex("cbb4ccb0b19e102369d9790f3e79b914fc50ad25ddaeb70d8d7314eeec4cf0eb"), bytes.fromhex("08c7f1591e14f2723e6af891aee71dcb")),
        "iboot_patches": IBOOT_B, "ibec_patches": IBEC_B, "kernel_patches": KERNEL_9B179,
    },
    "9B206": {
        "ramdisks": {"038-4352-023.dmg": (bytes.fromhex("92465acf6ddad6b675591294f34b95947477c5a14718facd5401062f55f4ebca"), bytes.fromhex("023ebcb7202aff587fcbd59f481093b3")),
                      "038-4343-021.dmg": (bytes.fromhex("f91fc6c171d2d8c684e86bb249a2016923f9f1d9c17b5a2fee2f27aafb05ef23"), bytes.fromhex("ad209848907a2084497e69fca6d72bec"))},
        "iboot_key": (bytes.fromhex("e96fbc5902029c97a8278f863ef09bad273c6cddca675739b83e84bf2d948a56"), bytes.fromhex("be165593144508c4aceb9cb9f00206c4")),
        "ibec_key": (bytes.fromhex("1e893d8c59fcb2042e2777f9db7dfc65b8801a1142cd56e5cdddc58ef95929da"), bytes.fromhex("fb7b6c119c1fef65bf604d26cae9eb70")),
        "kernel_key": (bytes.fromhex("d9e1f955fade0b20e63567243653164f0977b77324d4815c8f4c2bd5eceb7aff"), bytes.fromhex("4b3455932a2c1e6d77ed4b99900eb43f")),
        "iboot_patches": IBOOT_B, "ibec_patches": IBEC_B, "kernel_patches": KERNEL_9B206,
    },
}

class Error(Exception):
    pass


# --------------------------------------------------------------------------- #
# IPSW helpers
# --------------------------------------------------------------------------- #
def find_ipsw(argument: str | None) -> Path:
    if argument:
        path = Path(argument)
        if path.is_file():
            return path
        raise Error(f"IPSW not found: {path}")
    import os
    env = os.environ.get("N94_IPSW")
    if env and Path(env).is_file():
        return Path(env)
    for build in ("9A334", "9B206", "9B179", "9A406", "9A405"):
        candidates = sorted(Path("firmware/original").glob(f"*{build}*.ipsw"))
        if candidates:
            return candidates[0]
    candidates = sorted(Path("firmware/original").glob("*_Restore.ipsw"))
    if candidates:
        return candidates[0]
    raise Error("No IPSW given and none found in firmware/original/ (supported builds: "
                + ", ".join(sorted(BUILDS)) + ")")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_plists(zf: zipfile.ZipFile) -> tuple[dict, dict]:
    try:
        return plistlib.loads(zf.read("Restore.plist")), plistlib.loads(zf.read("BuildManifest.plist"))
    except Exception as exc:
        raise Error(f"Cannot parse Restore.plist/BuildManifest.plist: {exc}") from exc


def padding_of(restore: dict, manifest: dict) -> dict:
    return {
        "restore_plist": ((restore.get("SystemPartitionPadding") or {}).get("n94") or {}),
        "build_manifest": [
            (i.get("Info") or {}).get("SystemPartitionPadding") or {}
            for i in manifest.get("BuildIdentities") or []
        ],
        "minimum_system_partition": [
            (i.get("Info") or {}).get("MinimumSystemPartition")
            for i in manifest.get("BuildIdentities") or []
        ],
    }


def ramdisk_entry(zf: zipfile.ZipFile, manifest: dict) -> str:
    for identity in manifest.get("BuildIdentities") or []:
        path = ((identity.get("Manifest") or {}).get("RestoreRamDisk") or {}).get("Info", {}).get("Path")
        if path:
            return path
    raise Error("No RestoreRamDisk component in BuildManifest.plist")


# --------------------------------------------------------------------------- #
# Img3 (only what ramdisk patching needs)
# --------------------------------------------------------------------------- #
def img3_data_offset(data: bytes) -> tuple[int, int]:
    """Return (ciphertext_offset, ciphertext_length) of the DATA element."""
    if len(data) < 20 or data[:4] != b"3gmI":
        raise Error("Restore ramdisk is not an Img3 file")
    offset = 20
    while offset + 8 <= len(data):
        tag, size = struct.unpack("<4sI", data[offset:offset + 8])
        if size < 8 or offset + size > len(data):
            raise Error("Malformed Img3 element")
        if tag == b"ATAD":
            declared = struct.unpack("<I", data[offset + 8:offset + 12])[0]
            return offset + 12, declared
        offset += size
    raise Error("Img3 has no DATA element")


def aes_cbc(data: bytes, key: bytes, iv: bytes, *, encrypt: bool) -> bytes:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:
        raise Error("Install 'cryptography' (pip install cryptography)") from exc
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    op = cipher.encryptor() if encrypt else cipher.decryptor()
    usable = data[:len(data) // 16 * 16]
    return op.update(usable) + op.finalize()


def _img3_has_kbag(data: bytes) -> bool:
    offset = 20
    while offset + 8 <= len(data):
        tag, size = struct.unpack("<4sI", data[offset:offset + 8])
        if tag == b"GABK":
            return True
        if size < 8:
            break
        offset += size
    return False


def decrypt_img3(raw: bytes, key: bytes | None, iv: bytes | None) -> bytes:
    offset, length = img3_data_offset(raw)
    if not _img3_has_kbag(raw):  # unencrypted Img3 (e.g. 9A406 ramdisks)
        return raw[offset:offset + length]
    return aes_cbc(raw[offset:offset + length], key, iv, encrypt=False)  # type: ignore[arg-type]


def rebuild_img3(original: bytes, plaintext: bytes, key: bytes | None, iv: bytes | None) -> bytes:
    """New Img3 with DATA = plaintext (AES-CBC, zero-padded), all other
    elements preserved; sizes recomputed.  Unencrypted Img3s (no KBAG)
    keep their plaintext DATA as-is."""
    if _img3_has_kbag(original):
        padded = plaintext + b"\x00" * (-len(plaintext) % 16)
        ciphertext = aes_cbc(padded, key, iv, encrypt=True)  # type: ignore[arg-type]
    else:
        ciphertext = plaintext
    elements: list[tuple[bytes, bytes]] = []
    old_ct_len = 0
    offset = 20
    while offset + 8 <= len(original):
        tag, size = struct.unpack("<4sI", original[offset:offset + 8])
        if tag == b"ATAD":
            old_ct_len = struct.unpack("<I", original[offset + 8:offset + 12])[0]
            payload = struct.pack("<I", len(ciphertext)) + ciphertext
        else:
            payload = original[offset + 8:offset + size]
        elements.append((tag, payload))
        offset += size
    body = b"".join(tag + struct.pack("<I", len(payload) + 8) + payload for tag, payload in elements)
    total = 20 + len(body)
    field12 = struct.unpack("<I", original[12:16])[0] + (len(ciphertext) - old_ct_len)
    return struct.pack("<4sIII4s", b"3gmI", total, total - 20, field12 & 0xFFFFFFFF,
                       original[16:20]) + body


def apply_patches(data: bytes, patches: list[tuple[int, str, str]], label: str) -> bytes:
    """Apply (offset, before_hex, after_hex) patches; refuse on any mismatch."""
    buf = bytearray(data)
    for off, before_hex, after_hex in patches:
        before, after = bytes.fromhex(before_hex), bytes.fromhex(after_hex)
        if bytes(buf[off:off + len(before)]) != before:
            raise Error(f"{label} patch at {off:#x}: stock bytes not found (already patched?)")
        buf[off:off + len(after)] = after
    return bytes(buf)


def patches_present(data: bytes, patches: list[tuple[int, str, str]]) -> bool:
    return all(data[off:off + len(bytes.fromhex(after))] == bytes.fromhex(after)
               for off, _b, after in patches)


# --------------------------------------------------------------------------- #
# complzss (kernelcache) decompress/compress.  Header is 384 bytes:
# "complzss" + BE(adler32, decompressed_size, body_size); stream at 384.
# --------------------------------------------------------------------------- #
def lzss_decompress(blob: bytes) -> bytes:
    if blob[:8] != b"complzss":
        raise Error("Kernelcache payload is not complzss (wrong key?)")
    decomp_size, _comp_size = struct.unpack(">II", blob[12:20])
    ring = bytearray(4096)
    ring[0:4078] = b" " * 4078  # xpwn's decoder inits ring with spaces
    wpos = 4078
    out = bytearray()
    pos = 384
    while pos < len(blob) and len(out) < decomp_size:
        flag = blob[pos]
        pos += 1
        for bit in range(8):
            if (flag >> bit) & 1:
                if pos >= len(blob):
                    break
                byte = blob[pos]
                pos += 1
                out.append(byte)
                ring[wpos] = byte
                wpos = (wpos + 1) % 4096
            else:
                if pos + 1 >= len(blob):
                    break
                first, second = blob[pos], blob[pos + 1]
                pos += 2
                mpos = first | ((second & 0xF0) << 4)
                for _ in range((second & 0x0F) + 3):
                    byte = ring[mpos]
                    out.append(byte)
                    ring[wpos] = byte
                    wpos = (wpos + 1) % 4096
                    mpos = (mpos + 1) % 4096
            if len(out) >= decomp_size:
                break
    if len(out) < decomp_size:
        out.extend(b"\x00" * (decomp_size - len(out)))
    return bytes(out[:decomp_size])


def lzss_compress(data: bytes) -> bytes:
    """Greedy LZSS matching xpwn's decoder (non-overlapping matches only)."""
    import zlib
    body = bytearray()
    table: dict[bytes, list[int]] = {}
    n = len(data)
    pos = 0
    flag_pos = -1
    flag_bits = 0
    bit_count = 8  # force a fresh flag byte on first item
    while pos < n:
        best_len = 0
        best_q = -1
        if pos + 3 <= n:
            for q in reversed(table.get(data[pos:pos + 3], [])[-32:]):
                dist = pos - q
                if dist > 4096:
                    continue
                maxlen = min(18, n - pos, dist)
                length = 0
                while length < maxlen and data[q + length] == data[pos + length]:
                    length += 1
                if length > best_len:
                    best_len, best_q = length, q
                    if length >= 18:
                        break
        if bit_count == 8:
            flag_pos = len(body)
            body.append(0)
            flag_bits = 0
            bit_count = 0
        if best_len >= 3:
            ring_pos = (4078 + best_q) % 4096
            body.append(ring_pos & 0xFF)
            body.append(((ring_pos >> 4) & 0xF0) | (best_len - 3))
            step = best_len
        else:
            flag_bits |= 1 << bit_count
            body.append(data[pos])
            step = 1
        body[flag_pos] = flag_bits
        bit_count += 1
        for p in range(pos, pos + step):
            if p + 2 < n:
                table.setdefault(data[p:p + 3], []).append(p)
        pos += step
    header = bytearray(384)
    header[0:8] = b"complzss"
    struct.pack_into(">III", header, 8, zlib.adler32(data) & 0xFFFFFFFF, len(data), len(body))
    return bytes(header) + bytes(body)


def component_path(manifest: dict, name: str) -> str | None:
    for identity in manifest.get("BuildIdentities") or []:
        path = ((identity.get("Manifest") or {}).get(name) or {}).get("Info", {}).get("Path")
        if path:
            return path
    return None


def patch_nand_components(zin: zipfile.ZipFile, manifest: dict, cfg: dict) -> dict[str, bytes]:
    """Patched iBoot/iBEC/kernelcache Img3 replacements (NAND fix)."""
    out: dict[str, bytes] = {}
    for comp, patches_key, key_key in (
        ("iBoot", "iboot_patches", "iboot_key"),
        ("iBEC", "ibec_patches", "ibec_key"),
    ):
        path = component_path(manifest, comp)
        if not path:
            continue
        key, iv = cfg[key_key]
        raw = zin.read(path)
        patched = apply_patches(decrypt_img3(raw, key, iv), cfg[patches_key], comp)
        out[path] = rebuild_img3(raw, patched, key, iv)
    kpath = component_path(manifest, "KernelCache")
    if kpath:
        key, iv = cfg["kernel_key"]
        raw = zin.read(kpath)
        macho = apply_patches(lzss_decompress(decrypt_img3(raw, key, iv)), cfg["kernel_patches"], "kernelcache")
        out[kpath] = rebuild_img3(raw, lzss_compress(macho), key, iv)
    return out


# --------------------------------------------------------------------------- #
# Same-size plist rewrite inside the raw HFS+ ramdisk image
# --------------------------------------------------------------------------- #
def find_plist_xml(image: bytes, marker: bytes) -> tuple[int, int, bytes]:
    at = image.find(marker)
    if at == -1:
        raise Error(f"options plist containing {marker!r} not found in ramdisk image")
    start = image.rfind(b"<?xml", 0, at)
    end = image.find(b"</plist>", at)
    if start == -1 or end == -1:
        raise Error("options plist XML boundaries not found in ramdisk image")
    end += len(b"</plist>")
    return start, end, image[start:end]


def same_size_plist(original: bytes, mapping: dict) -> bytes:
    """Serialise mapping at exactly len(original) (compact XML + comment
    filler), so the HFS+ catalog (file size/extents) needs no change."""
    compact = plistlib.dumps(mapping, fmt=plistlib.FMT_XML, sort_keys=False)
    compact = compact.replace(b'<?xml version="1.0" encoding="UTF-8"?>\n', b'<?xml version="1.0"?>\n')
    compact = compact.replace(
        b'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        b'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n', b"")
    compact = b"\n".join(line.lstrip(b"\t ") for line in compact.split(b"\n")).rstrip()
    if not compact.endswith(b"</plist>") or len(compact) > len(original):
        raise Error("Patched plist does not fit the original file size; refusing")
    filler_len = len(original) - len(compact)
    if filler_len == 0:
        patched = compact
    elif filler_len >= 8:
        prefix = b"<!--n94-8gb-5"
        filler = prefix + b"x" * (filler_len - len(prefix) - 3) + b"-->"
        patched = compact[:-len(b"</plist>")] + filler + b"</plist>"
    else:
        raise Error("Patched plist does not fit the original file size; refusing")
    if len(patched) != len(original) or plistlib.loads(patched) != mapping:
        raise Error("Same-size plist validation failed")
    return patched


def patch_ramdisk(raw_img3: bytes, capacity: int, keyiv: tuple[bytes, bytes] | None) -> bytes:
    key, iv = keyiv if keyiv else (None, None)
    plain = decrypt_img3(raw_img3, key, iv)
    start, end, xml = find_plist_xml(plain, b"MinimumSystemPartition")
    options = plistlib.loads(xml)
    padding = options.setdefault("SystemPartitionPadding", {})
    padding[str(capacity)] = capacity * 10
    patched_xml = same_size_plist(xml, options)
    new_plain = plain[:start] + patched_xml + plain[end:]
    rebuilt = rebuild_img3(raw_img3, new_plain, key, iv)
    # validate by re-decrypting
    _s, _e, check_xml = find_plist_xml(decrypt_img3(rebuilt, key, iv), b"MinimumSystemPartition")
    if plistlib.loads(check_xml) != options:
        raise Error("Ramdisk patch validation failed")
    return rebuilt


def patch_plists(restore: dict, manifest: dict, capacity: int) -> tuple[bytes, bytes]:
    (restore.get("SystemPartitionPadding") or {}).setdefault("n94", {})[str(capacity)] = capacity * 10
    for identity in manifest.get("BuildIdentities") or []:
        (identity.setdefault("Info", {}).setdefault("SystemPartitionPadding", {}))[str(capacity)] = capacity * 10
    dump = lambda d: plistlib.dumps(d, fmt=plistlib.FMT_XML, sort_keys=True)
    return dump(restore), dump(manifest)


# --------------------------------------------------------------------------- #
# Build & verify
# --------------------------------------------------------------------------- #
def build(source: Path, output: Path, capacity: int = 8) -> dict:
    if source.resolve() == output.resolve():
        raise Error("Refusing to overwrite the original IPSW; choose another --out")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as zin:
        restore, manifest = read_plists(zin)
        build_id = str(manifest.get("ProductBuildVersion"))
        cfg = BUILDS.get(build_id)
        if cfg is None:
            raise Error(f"Unsupported build {build_id!r} (supported: {', '.join(sorted(BUILDS))})")
        patched_restore, patched_manifest = patch_plists(restore, manifest, capacity)
        replacements = {"Restore.plist": patched_restore, "BuildManifest.plist": patched_manifest}
        ramdisk_paths: list[str] = []
        for identity in manifest.get("BuildIdentities") or []:
            p = ((identity.get("Manifest") or {}).get("RestoreRamDisk") or {}).get("Info", {}).get("Path")
            if p and p not in ramdisk_paths:
                ramdisk_paths.append(p)
        for ramdisk in ramdisk_paths:
            name = Path(ramdisk).name
            if name not in cfg["ramdisks"]:
                continue  # e.g. Update ramdisk of an unlisted variant; Erase is the one DRA uses
            replacements[ramdisk] = patch_ramdisk(zin.read(ramdisk), capacity, cfg["ramdisks"][name])
        replacements.update(patch_nand_components(zin, manifest, cfg))
        with zipfile.ZipFile(output, "w", allowZip64=True,
                             compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for info in zin.infolist():
                new = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new.compress_type = info.compress_type
                new.external_attr = info.external_attr
                new.internal_attr = info.internal_attr
                new.create_system = info.create_system
                # No force_zip64: xpwn/powdersn0w's zip reader rejects
                # ZIP64 (extract_version 45) entries.  The stock IPSW is
                # plain deflate (version 20); mirror that.
                if info.filename in replacements:
                    with zout.open(new, mode="w") as dst:
                        dst.write(replacements[info.filename])
                elif info.filename.endswith("/"):
                    zout.writestr(new, b"")
                else:
                    with zin.open(info) as src, zout.open(new, mode="w") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
        order = [i.filename for i in zin.infolist()]
    result = verify(output, reference=source, capacity=capacity)
    report = {
        "source": str(source), "source_sha256": sha256_file(source),
        "output": str(output), "output_sha256": sha256_file(output),
        "output_size": output.stat().st_size, "capacity_gb": capacity,
        "replaced_entries": sorted(replacements), "verification": result,
        "nand_fix": "iBoot/iBEC/kernelcache patched for late-4S single-CE PPN NAND (partition-table "
                    "major 1 pool sizing), derived from evi0s/ios5nandpatcher on stock images of this build.",
        "legacy_ios_kit": "Use as DRA v6 target IPSW in Legacy iOS Kit (see README for the required local SHA1-record patch).",
    }
    output.with_suffix(output.suffix + ".sha256").write_text(
        f"{report['output_sha256']}  {output.name}\n")
    output.with_suffix(".patch-report.json").write_text(json.dumps(report, indent=2))
    return report


def verify(path: Path, reference: Path | None = None, capacity: int = 8) -> dict:
    checks: list[tuple[str, bool, str]] = []
    def check(name: str, ok: bool, detail: str = ""):
        checks.append((name, bool(ok), detail))
    entries: list[str] = []
    if not path.is_file() or not zipfile.is_zipfile(path):
        return {"ok": False, "checks": [{"check": "is_zip", "ok": False, "detail": str(path)}]}
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        check("zip_crc", bad is None, bad or "")
        entries = zf.namelist()
        try:
            restore, manifest = read_plists(zf)
            check("plists_parse", True)
        except Error as exc:
            check("plists_parse", False, str(exc))
            restore = manifest = {}
    if manifest:
        wanted = f"{capacity}"
        value = capacity * 10
        pads = padding_of(restore, manifest)
        check("padding_in_restore_plist", pads["restore_plist"].get(wanted) == value, str(pads["restore_plist"]))
        check("padding_in_build_manifest",
              bool(pads["build_manifest"]) and all(p.get(wanted) == value for p in pads["build_manifest"]),
              str(pads["build_manifest"]))
        missing = [c["Info"]["Path"] for i in manifest.get("BuildIdentities") or []
                   for c in (i.get("Manifest") or {}).values()
                   if (c.get("Info") or {}).get("Path") and c["Info"]["Path"] not in entries]
        check("manifest_components_present", not missing, ", ".join(sorted(set(missing))[:5]))
        cfg = BUILDS.get(str(manifest.get("ProductBuildVersion")))
        if cfg is not None:
            try:
                with zipfile.ZipFile(path) as zf:
                    iboot_path = component_path(manifest, "iBoot")
                    if iboot_path:
                        plain = decrypt_img3(zf.read(iboot_path), *cfg["iboot_key"])
                        check("nand_patches_iboot", patches_present(plain, cfg["iboot_patches"]))
                    kpath = component_path(manifest, "KernelCache")
                    if kpath:
                        macho = lzss_decompress(decrypt_img3(zf.read(kpath), *cfg["kernel_key"]))
                        check("nand_patches_kernelcache", patches_present(macho, cfg["kernel_patches"]))
            except Exception as exc:
                check("nand_patches", False, str(exc))
    if reference:
        with zipfile.ZipFile(reference) as zf:
            check("entry_order_matches_reference", entries == zf.namelist())
    return {"ok": all(ok for _n, ok, _d in checks),
            "checks": [{"check": n, "ok": ok, "detail": d} for n, ok, d in checks],
            "sha256": sha256_file(path)}


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def cmd_info(args) -> int:
    path = find_ipsw(args.ipsw)
    with zipfile.ZipFile(path) as zf:
        restore, manifest = read_plists(zf)
        pad = padding_of(restore, manifest)
        print(f"IPSW:      {path} ({path.stat().st_size} bytes)")
        print(f"Version:   iOS {manifest.get('ProductVersion')} ({manifest.get('ProductBuildVersion')})")
        print(f"Entries:   {len(zf.namelist())}")
        print(f"MinimumSystemPartition (MiB): {pad['minimum_system_partition']}")
        print(f"SystemPartitionPadding: {pad['restore_plist']}")
        print(f"Ramdisk:   {ramdisk_entry(zf, manifest)}")
        print(f"Padding for 8GB: {'present (' + str(pad['restore_plist'].get('8')) + ')' if '8' in pad['restore_plist'] else 'MISSING — run: n94-8gb-5 patch'}")
    if args.sha256:
        print(f"SHA-256:   {sha256_file(path)}")
    return 0


def cmd_patch(args) -> int:
    source = find_ipsw(args.ipsw)
    if args.out:
        output = Path(args.out)
    else:
        with zipfile.ZipFile(source) as zf:
            _restore, manifest = read_plists(zf)
        # Name must end in Restore.ipsw (Legacy iOS Kit picker filter).
        output = Path("firmware/modified") / (
            f"iPhone4,1_{manifest.get('ProductVersion')}_{manifest.get('ProductBuildVersion')}_8GB_Restore.ipsw")
    report = build(source, output, args.capacity)
    print(f"Created: {output}")
    print(f"SHA-256: {report['output_sha256']}")
    print(f"Verify:  {'OK' if report['verification']['ok'] else 'FAILED — see patch report'}")
    print("Legacy iOS Kit: use as DRA v6 Target IPSW (see README).")
    return 0 if report["verification"]["ok"] else 1


def cmd_verify(args) -> int:
    path = find_ipsw(args.ipsw)
    result = verify(path, Path(args.reference) if args.reference else None, args.capacity)
    print(f"Verify {path}: {'OK' if result['ok'] else 'FAILED'}")
    for c in result["checks"]:
        print(f"  [{'OK' if c['ok'] else 'FAIL'}] {c['check']} {c['detail']}")
    print(f"SHA-256: {result.get('sha256')}")
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="n94-8gb-5", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version="n94-8gb-5 0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("info", "summarise an IPSW"), ("patch", "create patched IPSW"),
                            ("verify", "verify a created/original IPSW")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("ipsw", nargs="?", default=None)
        if name == "info":
            p.add_argument("--sha256", action="store_true")
        if name == "patch":
            p.add_argument("--out", default=None)
            p.add_argument("--capacity", type=int, default=8)
        if name == "verify":
            p.add_argument("--reference", default=None)
            p.add_argument("--capacity", type=int, default=8)
    # `build` is an alias for `patch`
    p = sub.add_parser("build", help="alias for patch")
    p.add_argument("ipsw", nargs="?", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--capacity", type=int, default=8)
    args = parser.parse_args(argv)
    try:
        if args.command == "info":
            return cmd_info(args)
        if args.command in ("patch", "build"):
            return cmd_patch(args)
        return cmd_verify(args)
    except Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
