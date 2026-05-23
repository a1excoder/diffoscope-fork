#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2026 Paul Spooren <mail@aparcar.org>
#
# diffoscope is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# diffoscope is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with diffoscope.  If not, see <https://www.gnu.org/licenses/>.

"""
Tests for the Alpine APK v3 comparator.

Instead of carrying real Alpine .apk fixtures (each is hundreds of kB),
these tests synthesise tiny but spec-conformant v3 packages on the fly.
The builder writes only the fields the parser actually reads, so it
exercises the wire format end-to-end without ballooning the repo.
"""

import struct
import zlib

import pytest

from diffoscope.config import Config
from diffoscope.comparators.alpine_apk import (
    AlpineApkFile,
    ADBI_DEP_NAME,
    ADBI_DI_FILES,
    ADBI_FI_NAME,
    ADBI_FI_SIZE,
    ADBI_FI_TARGET,
    ADBI_PI_BUILD_TIME,
    ADBI_PI_DEPENDS,
    ADBI_PI_NAME,
    ADBI_PI_VERSION,
    ADBI_PKG_PATHS,
    ADBI_PKG_PKGINFO,
    _AdbError,
    _decompress_outer,
    _materialize,
    _parse_apk_v3,
    _render_pkginfo,
    _T_ARRAY,
    _T_BLOB8,
    _T_INT,
    _T_OBJECT,
)
from diffoscope.comparators.missing_file import MissingFile

from ..utils.data import init_file


# Wire constants used by the synthesiser — kept local since they don't
# belong in the production module.
_ADB_FORMAT_MAGIC = 0x2E424441  # "ADB."
_SCHEMA_PACKAGE = 0x676B6370    # "pckg"
_BLOCK_ADB = 0
_BLOCK_DATA = 2


def _tag(ty, val):
    return (ty << 28) | val


def _build_v3_apk(
    name=b"hello",
    version=b"1.0-r0",
    files=(("world", b"hi!"),),
    depends=(),
    compress=True,
):
    """Return the raw bytes of a minimal valid v3 .apk.

    ``files`` is an iterable of (relative_name, content_bytes) pairs;
    all files are placed in a single directory with an empty name (the
    package root). ``compress`` chooses between the ``ADBd`` (raw
    deflate) and ``ADB.`` (uncompressed) outer envelopes.
    """
    buf = bytearray(8)  # adb_hdr: compat=0 ver=0 reserved=0; root patched below

    def reserve(num_slots):
        """Reserve a 4-byte-aligned object/array with num_slots slots."""
        while len(buf) & 3:
            buf.append(0)
        offs = len(buf)
        buf.extend(struct.pack("<I", num_slots))
        buf.extend(b"\x00" * (4 * (num_slots - 1)))
        return offs

    def patch(container_offs, slot, value):
        struct.pack_into("<I", buf, container_offs + 4 * slot, value)

    def blob8(b):
        offs = len(buf)
        buf.append(len(b))
        buf.extend(b)
        return _tag(_T_BLOB8, offs)

    # ADBI_PKG_MAX == 6 → 6 slots (count + 5 fields).
    pkg = reserve(6)
    struct.pack_into("<I", buf, 4, _tag(_T_OBJECT, pkg))

    # ADBI_PI_MAX == 22 → 22 slots.
    info = reserve(22)
    patch(pkg, ADBI_PKG_PKGINFO, _tag(_T_OBJECT, info))
    patch(info, ADBI_PI_NAME, blob8(name))
    patch(info, ADBI_PI_VERSION, blob8(version))
    patch(info, ADBI_PI_BUILD_TIME, _tag(_T_INT, 100))

    if depends:
        deps = reserve(1 + len(depends))
        for i, dep_name in enumerate(depends, 1):
            dep_obj = reserve(4)  # ADBI_DEP_MAX
            patch(dep_obj, ADBI_DEP_NAME, blob8(dep_name))
            patch(deps, i, _tag(_T_OBJECT, dep_obj))
        patch(info, ADBI_PI_DEPENDS, _tag(_T_ARRAY, deps))

    # One directory with all the requested files.
    file_objs = []
    for rel, content in files:
        fobj = reserve(7)  # ADBI_FI_MAX
        patch(fobj, ADBI_FI_NAME, blob8(rel.encode("utf-8")))
        patch(fobj, ADBI_FI_SIZE, _tag(_T_INT, len(content)))
        file_objs.append(fobj)
    files_arr = reserve(1 + len(file_objs))
    for i, fobj in enumerate(file_objs, 1):
        patch(files_arr, i, _tag(_T_OBJECT, fobj))

    dir_obj = reserve(4)  # ADBI_DI_MAX; DI_NAME left NULL = package root
    patch(dir_obj, ADBI_DI_FILES, _tag(_T_ARRAY, files_arr))

    paths_arr = reserve(2)
    patch(paths_arr, 1, _tag(_T_OBJECT, dir_obj))
    patch(pkg, ADBI_PKG_PATHS, _tag(_T_ARRAY, paths_arr))

    adb_payload = bytes(buf)

    def pack_block(block_type, payload):
        type_size = (block_type << 30) | (4 + len(payload))
        head = struct.pack("<I", type_size)
        pad = (-(len(head) + len(payload))) & 7
        return head + payload + b"\x00" * pad

    blocks = pack_block(_BLOCK_ADB, adb_payload)
    for i, (_, content) in enumerate(files, 1):
        # path_idx == 1 (the sole directory), file_idx == i (1-based)
        blocks += pack_block(_BLOCK_DATA, struct.pack("<II", 1, i) + content)

    file_header = struct.pack("<II", _ADB_FORMAT_MAGIC, _SCHEMA_PACKAGE)
    inner = file_header + blocks

    if not compress:
        return b"ADB." + inner
    c = zlib.compressobj(level=6, wbits=-15)
    return b"ADBd" + c.compress(inner) + c.flush()


# --- helpers --------------------------------------------------------------


def _write_apk(path, **kwargs):
    path.write_bytes(_build_v3_apk(**kwargs))
    return init_file(str(path))


# --- outer envelope -------------------------------------------------------


def test_decompress_outer_uncompressed():
    # The bytes returned should start with the inner file-header magic.
    inner = _decompress_outer(_build_v3_apk(compress=False))
    assert inner[:4] == b"ADB."


def test_decompress_outer_deflate():
    inner = _decompress_outer(_build_v3_apk(compress=True))
    assert inner[:4] == b"ADB."


def test_decompress_outer_cspec_uncompressed():
    # ADBc with alg=0 (ADB_COMP_NONE) is a valid uncompressed body, per
    # apk-tools' adb_comp.c — make sure we don't reject it.
    raw = _build_v3_apk(compress=False)
    assert raw[:4] == b"ADB."
    cspec = b"ADBc" + b"\x00\x01" + raw[4:]
    inner = _decompress_outer(cspec)
    assert inner[:4] == b"ADB."


def test_decompress_outer_cspec_zstd():
    # ADBc with alg=2 (zstd). Use whichever backend the test environment
    # has; skip if neither is available.
    from diffoscope.comparators import alpine_apk

    if alpine_apk.zstandard is not None:
        compress = alpine_apk.zstandard.ZstdCompressor().compress
    elif alpine_apk._stdlib_zstd is not None:
        compress = alpine_apk._stdlib_zstd.compress
    else:
        pytest.skip("no zstd backend available (need 'zstandard' or Python 3.14+)")

    raw = _build_v3_apk(compress=False)
    payload = compress(raw[4:])
    cspec = b"ADBc" + b"\x02\x00" + payload
    inner = _decompress_outer(cspec)
    assert inner[:4] == b"ADB."


def test_decompress_outer_cspec_zstd_via_stdlib(monkeypatch):
    # Pin the test to the stdlib fallback path even when 'zstandard' is
    # installed, so both backends stay exercised.
    from diffoscope.comparators import alpine_apk

    if alpine_apk._stdlib_zstd is None:
        pytest.skip("stdlib 'compression.zstd' not available (needs Python 3.14+)")
    monkeypatch.setattr(alpine_apk, "zstandard", None)

    raw = _build_v3_apk(compress=False)
    payload = alpine_apk._stdlib_zstd.compress(raw[4:])
    cspec = b"ADBc" + b"\x02\x00" + payload
    inner = alpine_apk._decompress_outer(cspec)
    assert inner[:4] == b"ADB."


def test_decompress_outer_rejects_non_adb():
    with pytest.raises(_AdbError):
        _decompress_outer(b"\x1f\x8bnot-an-apk")


def test_decompress_outer_rejects_unknown_compression():
    with pytest.raises(_AdbError):
        _decompress_outer(b"ADBc" + b"\x7f\x00" + b"junk")


# --- parser & renderer ----------------------------------------------------


def test_parse_minimal_package(tmp_path):
    p = tmp_path / "minimal.apk"
    p.write_bytes(_build_v3_apk(name=b"foo", version=b"1.2-r0"))
    parsed = _parse_apk_v3(str(p))
    assert parsed.schema == _SCHEMA_PACKAGE
    assert len(parsed.data_blocks) == 1


def test_render_pkginfo_emits_basic_fields(tmp_path):
    p = tmp_path / "pkg.apk"
    p.write_bytes(
        _build_v3_apk(
            name=b"foo",
            version=b"1.2-r0",
            depends=(b"libc", b"libssl"),
        )
    )
    rendered = _render_pkginfo(_parse_apk_v3(str(p)))
    assert "name = foo" in rendered
    assert "version = 1.2-r0" in rendered
    assert "depends = libc" in rendered
    assert "depends = libssl" in rendered


def test_materialize_writes_files(tmp_path):
    p = tmp_path / "pkg.apk"
    p.write_bytes(
        _build_v3_apk(files=(("hello.txt", b"hi"), ("readme", b"yo")))
    )
    dest = tmp_path / "extract"
    dest.mkdir()
    members = _materialize(_parse_apk_v3(str(p)), str(dest))
    assert members == ["hello.txt", "readme"]
    assert (dest / "hello.txt").read_bytes() == b"hi"
    assert (dest / "readme").read_bytes() == b"yo"


def test_parse_rejects_garbage(tmp_path):
    p = tmp_path / "bad.apk"
    p.write_bytes(b"\x1f\x8bnot-an-apk-at-all")
    with pytest.raises(_AdbError):
        _parse_apk_v3(str(p))


# --- comparator-level behaviour ------------------------------------------


def test_identification(tmp_path):
    apk = _write_apk(tmp_path / "test.apk")
    assert isinstance(apk, AlpineApkFile)


def test_self_compare_no_diff(tmp_path):
    apk = _write_apk(tmp_path / "test.apk")
    assert apk.compare(apk) is None


def test_diff_between_two_versions(tmp_path):
    a = _write_apk(tmp_path / "a.apk", version=b"1.0-r0")
    b = _write_apk(tmp_path / "b.apk", version=b"2.0-r0")
    diff = a.compare(b)
    assert diff is not None
    # compare_details surfaces the pkginfo block first.
    pkginfo_detail = diff.details[0]
    assert pkginfo_detail.source1 == "pkginfo"
    assert "version = 1.0-r0" in pkginfo_detail.unified_diff
    assert "version = 2.0-r0" in pkginfo_detail.unified_diff


def test_diff_picks_up_payload_changes(tmp_path):
    a = _write_apk(tmp_path / "a.apk", files=(("greeting", b"hello"),))
    b = _write_apk(tmp_path / "b.apk", files=(("greeting", b"world"),))
    diff = a.compare(b)
    assert diff is not None
    sources = {d.source1 for d in diff.details}
    # Container recursion should surface the changed payload file.
    assert "greeting" in sources


def test_compare_non_existing(monkeypatch, tmp_path):
    monkeypatch.setattr(Config(), "new_file", True)
    apk = _write_apk(tmp_path / "test.apk")
    diff = apk.compare(MissingFile("/nonexisting", apk))
    assert diff.source2 == "/nonexisting"
