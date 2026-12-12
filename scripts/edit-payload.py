#!/usr/bin/env python3
"""Rewrite the UniXNU menu config inside a built payload without a full rebuild.

The payload is a UNXNFAT1 container: 1 MiB FAT sectors compressed with TianoCompress. This script
extracts the embedded boot image ramdisk, decodes it, edits EFI/UniXNU/unixnu.toml with mtools,
re-encodes it, and writes the new payload. Runs where TianoCompress and mtools exist (the CI job).

usage: edit-payload.py BOOT_IMG OUT_PAYLOAD [--default N] [--timeout S]
"""
import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PAGE = 4096


def run(*args):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f'{" ".join(str(a) for a in args)} failed:\n{result.stdout}\n{result.stderr}')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('boot_img', type=Path)
    parser.add_argument('out_payload', type=Path)
    parser.add_argument('--default', default='1')
    parser.add_argument('--timeout', default='0')
    args = parser.parse_args()

    boot = args.boot_img.read_bytes()
    kernel_size, ramdisk_size = struct.unpack_from('<I', boot, 8)[0], struct.unpack_from('<I', boot, 12)[0]
    start = PAGE * (1 + -(-kernel_size // PAGE))
    payload = boot[start:start + ramdisk_size]
    if not payload.startswith(b'UNXNFAT1'):
        raise SystemExit('boot image ramdisk is not a UNXNFAT1 payload')

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from unixnu import ramdisk  # noqa: E402

    print(f'payload {len(payload):,} bytes, magic {payload[:8]!r}')
    header = ramdisk.HEADER.unpack_from(payload, 0)
    print(f'header magic={header[0]!r} size={header[1]:#x} chunk={header[2]:#x} count={header[3]}')
    print(f'first entries {[ramdisk.ENTRY.unpack_from(payload, ramdisk.HEADER.size + i * ramdisk.ENTRY.size) for i in range(3)]}')
    print(f'table end {ramdisk.HEADER.size + header[3] * ramdisk.ENTRY.size}')
    bad = [i for i in range(header[3])
           if (lambda e: e[0] < ramdisk.HEADER.size + header[3] * ramdisk.ENTRY.size or e[1] < 8 or e[0] + e[1] > len(payload))(
               ramdisk.ENTRY.unpack_from(payload, ramdisk.HEADER.size + i * ramdisk.ENTRY.size))]
    print(f'bad entries {bad[:5]} of {header[3]}')

    with tempfile.TemporaryDirectory(prefix='payload-edit-') as name:
        work = Path(name)
        packed = work / 'payload.img'
        fat = work / 'payload.fat'
        packed.write_bytes(payload)
        ramdisk.decode(packed, fat, '.', 'refer/edk2')
        print(f'decoded FAT {fat.stat().st_size:,} bytes')

        index = work / 'unixnu.toml'
        run('mcopy', '-o', '-i', fat, '::/EFI/UniXNU/unixnu.toml', index)
        text = index.read_text()
        print('--- unixnu.toml before ---')
        print(text)

        def set_key(document, key, value):
            pattern = re.compile(rf'^{key}\s*=.*$', re.M)
            if pattern.search(document):
                return pattern.sub(f'{key} = {value}', document, count=1)
            return f'{key} = {value}\n' + document

        text = set_key(text, 'default', f'"{args.default}"')
        text = set_key(text, 'timeout', args.timeout)
        text = set_key(text, 'fallback_timeout', args.timeout)
        index.write_text(text)
        print('--- unixnu.toml after ---')
        print(text)

        run('mcopy', '-o', '-i', fat, index, '::/EFI/UniXNU/unixnu.toml')
        ramdisk.encode(fat, args.out_payload, '.', 'refer/edk2')
        print(f'wrote {args.out_payload} ({args.out_payload.stat().st_size:,} bytes)')


if __name__ == '__main__':
    main()
