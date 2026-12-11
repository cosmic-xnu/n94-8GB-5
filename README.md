# n94-8GB-5

An IPSW builder to fix iOS 5.x for iPhone 4S 8GB models

Use with [Legacy iOS Kit](https://github.com/LukeZGD/Legacy-iOS-Kit).    
Supported builds all iOS 5 builds and drop any of those IPSWs into `firmware/original/`.

Single-file Python script (`main.py` in the repo root, run it
directly with `./main.py …`, or install it for the `n94-8gb-5`
command). It only creates/verifies
the IPSW file, Legacy iOS Kit handles everything device-side.

## Why

The 8GB 4S shipped in 2013 with iOS 7.0. Stock 11A465 (2013) predates it
and has **no `SystemPartitionPadding` entry for 8GB** in `Restore.plist`,
`BuildManifest.plist`, or the restore ramdisk's `options.n94.plist`
(only 16/32/64). Every entry is `capacity × 10` MiB and 6.1.3 adds
`"8": 80`, so that is the missing value. (The expanded 5.0 rootfs is
1006.2 MiB vs `MinimumSystemPartition=1006`, leaving no headroom for a
zero-padding fallback.)

`patch` adds `"8": 80` in all three places, the ramdisk copy via a
same-size in-place rewrite inside its HFS+ image, re-encrypted with the
published ramdisk key, and rebuilds the IPSW with everything else
byte-for-byte from the original, in the original entry order.

It also patches **iBoot, iBEC and the kernelcache** for the late-4S NAND:
those units have a single-chip-enable PPN NAND whose partition table is
major version 1 with pool partitions, which 5.0's iBoot/kernel misread
(sizing every partition by the global bank count), so the storage keys
written by the 6.1.3 restore are never found and the device loops to the
white Recovery screen. The byte patches were derived by running
[evi0s's ios5nandpatcher](https://github.com/evi0s/ios5nandpatcher)
(GPL-3.0; see Legacy iOS Kit discussion #1312) on each stock build's
images, patched outputs are byte-identical to the patcher's for every
supported build. The same failure also caused a wake-from-sleep panic
in 5.x's `AppleIOPFMI`, which the kernel patches address as well.

## Install

Python ≥3.9, Linux (x86_64/ARM64) or macOS (Intel/ARM64):

```bash
pipx install .        # recommended
# or: python3 -m pip install .
```

Only dependency: `cryptography` (wheels for all supported platforms).

Put the original IPSW in `firmware/original/`, e.g.:

```
iPhone4,1_5.0_9A334_Restore.ipsw
iPhone4,1_5.1.1_9B206_Restore.ipsw
```

Auto-discovery prefers 9A334, then 9B206, 9B179, 9A406, 9A405; pass an
explicit path to choose another build.

## Usage

```bash
n94-8gb-5 info                 # summarise the IPSW (auto-discovered)
n94-8gb-5 patch                # create firmware/modified/...ipsw + patch report
n94-8gb-5 verify firmware/modified/*.ipsw \
  --reference firmware/original/iPhone4,1_5.0_9A334_Restore.ipsw
```

`build` is an alias for `patch`. Every command accepts an explicit IPSW
path instead of auto-discovery (`$N94_IPSW` also works).

Output: the patched `.ipsw`, a `.sha256` sidecar, and a
`.patch-report.json` (source/output hashes, replaced entries,
verification checks). The source IPSW is never overwritten.

## In Legacy iOS Kit

The 4S needs **DRA v6** for an untethered blobless downgrade, so the
created file is used as the DRA target:

1. Run Legacy iOS Kit (`./restore.sh`) → **Restore/Downgrade → DRA v6**.
2. **Target IPSW:** browse-select the created file
   (`firmware/modified/iPhone4,1_5.0_9A334_8GB_Restore.ipsw`, note the
   `Restore.ipsw` ending, which the picker filters on). Accept the
   SHA1-mismatch warning (expected: it's a modified IPSW).
3. **Base IPSW:** the stock 6.1.3 IPSW.

One local Legacy iOS Kit change is required for this to work: on SHA1
mismatch, `ipsw_verify()` returns without setting `device_target_sha1`,
so the generated firmware bundle gets an empty SHA1 and powdersn0w
fails with "Could not load IPSW". Record the actual hash in that branch:

```bash
# in Legacy iOS Kit's restore.sh, ipsw_verify() mismatch branch:
ipsw_base_validate=1
+device_base_sha1="$IPSWSHA1L"     # add
else
ipsw_validate=1
+device_target_sha1="$IPSWSHA1L"   # add
```

Also enable the **Later iPhone 4S NAND Option** prompt (or pass
`--nand-patch`) during DRA: it adds the `Trek-personalized.zip` symlink
iOS 5 needs to bring the baseband up (without it, activation fails).
Our local Legacy iOS Kit copies have both 2-line SHA1 and symlink
changes applied (backups: `restore.sh.bak-before-n94-custom`,
`restore.sh.bak-before-trek-link`).

Legacy iOS Kit then handles device mode entry, powdersn0w custom-IPSW
creation and the restore. Note: if you rebuild this project's IPSW,
delete Legacy iOS Kit's cached `iPhone4,1_5.0_<build>_Custom*.ipsw` in
its root folder first, otherwise it reports "Found existing Custom
IPSW. Skipping IPSW creation" and restores the stale file. (The rebuilt
archive deliberately avoids ZIP64
entries, plain deflate like the stock IPSW, because xpwn/powdersn0w's
zip reader rejects extract_version 45 entries.)

MIT, see [LICENSE](LICENSE). Firmware keys are published research data
(The Apple Wiki); firmware binaries are Apple's and are never included.
Not affiliated with Legacy iOS Kit.
