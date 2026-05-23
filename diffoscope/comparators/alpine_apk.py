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
Pure-Python reader for Alpine APK v3 packages.

The v3 format (see apk-tools' doc/apk-v3.5.scd and src/adb.h) wraps an
"ADB" binary container in an outer 4-byte compression envelope:

    "ADB."   uncompressed
    "ADBd"   raw deflate (zlib with negative window bits)
    "ADBc"   followed by {alg: u8, level: u8}; alg 1 = deflate, 2 = zstd

After decompression the stream is:

    adb_file_header { u32 magic = 0x2e424441 ('ADB.'); u32 schema; }
    sequence of 8-byte-aligned blocks

Each block starts with a u32 ``type_size`` whose high 2 bits are the block
type (ADB=0, SIG=1, DATA=2, EXT=3) and low 30 bits are the raw size. An EXT
block extends to 16 bytes: { type_size, reserved, u64 x_size } where the
real type lives in the low 30 bits of type_size and the real size in x_size.

The ADB block holds a typed object tree (NULL/TRUE/FALSE / int / int32 /
int64 / blob8/16/32 / array / object). Each value is a 32-bit tag with the
top 4 bits encoding the type and the low 28 bits either the immediate
value (direct types) or an offset within the ADB block payload (indirect
types). The block payload begins with an 8-byte ``adb_hdr`` whose ``root``
field at offset 4 is the tag of the root value.

DATA blocks carry the package's file bytes, each prefixed with
``{u32 path_idx, u32 file_idx}`` that picks the matching file out of the
ADB tree at PKG.paths[path_idx].files[file_idx]. Iteration order on both
sides is fixed and must agree (mirrors apk-tools' extract_v3.c).
"""

import io
import os
import logging
import stat
import struct
import zlib

from diffoscope.difference import Difference
from diffoscope.exc import ContainerExtractionError
from diffoscope.tempfiles import get_temporary_directory
from diffoscope.tools import python_module_missing

from .utils.archive import Archive, ArchiveMember
from .utils.file import File

logger = logging.getLogger(__name__)

try:
    import zstandard
except ImportError:
    zstandard = None

# Python 3.14+ ships a zstd module in the stdlib (PEP 784); used as a
# fallback so users on a stdlib-only install can still read zstd packages.
try:
    from compression import zstd as _stdlib_zstd
except ImportError:
    _stdlib_zstd = None

if zstandard is None and _stdlib_zstd is None:
    python_module_missing("zstandard")


# Outer compression envelope.
_OUTER_MAGIC_NONE = b"ADB."
_OUTER_MAGIC_DEFLATE = b"ADBd"
_OUTER_MAGIC_CSPEC = b"ADBc"

# adb_file_header.magic — little-endian "ADB."
_ADB_FORMAT_MAGIC = 0x2E424441

# Schema ids we recognise as the root object of an APK.
_SCHEMA_PACKAGE = 0x676B6370  # 'pckg'
_SCHEMA_INDEX = 0x78646E69    # 'indx' — produced by `apk mkndx`, not a package

# Block types (top 2 bits of type_size).
_BLOCK_ADB, _BLOCK_SIG, _BLOCK_DATA, _BLOCK_EXT = 0, 1, 2, 3
_BLOCK_ALIGN = 8

# Value type codes (top 4 bits of an adb_val_t).
_T_SPECIAL = 0x0
_T_INT = 0x1
_T_INT32 = 0x2
_T_INT64 = 0x3
_T_BLOB8 = 0x8
_T_BLOB16 = 0x9
_T_BLOB32 = 0xA
_T_ARRAY = 0xD
_T_OBJECT = 0xE
_TYPE_MASK = 0xF0000000
_VALUE_MASK = 0x0FFFFFFF

# Special atoms.
_SPEC_NULL = 0
_SPEC_TRUE = 1
_SPEC_FALSE = 2

# Schema field indices we walk through (see apk-tools src/apk_adb.h).
ADBI_PKG_PKGINFO = 1
ADBI_PKG_PATHS = 2

ADBI_PI_NAME = 1
ADBI_PI_VERSION = 2
ADBI_PI_HASHES = 3
ADBI_PI_DESCRIPTION = 4
ADBI_PI_ARCH = 5
ADBI_PI_LICENSE = 6
ADBI_PI_ORIGIN = 7
ADBI_PI_MAINTAINER = 8
ADBI_PI_URL = 9
ADBI_PI_REPO_COMMIT = 10
ADBI_PI_BUILD_TIME = 11
ADBI_PI_INSTALLED_SIZE = 12
ADBI_PI_FILE_SIZE = 13
ADBI_PI_PROVIDER_PRIORITY = 14
ADBI_PI_DEPENDS = 15
ADBI_PI_PROVIDES = 16
ADBI_PI_REPLACES = 17
ADBI_PI_INSTALL_IF = 18
ADBI_PI_RECOMMENDS = 19
ADBI_PI_LAYER = 20
ADBI_PI_TAGS = 21

ADBI_DI_NAME = 1
ADBI_DI_ACL = 2
ADBI_DI_FILES = 3

ADBI_FI_NAME = 1
ADBI_FI_ACL = 2
ADBI_FI_SIZE = 3
ADBI_FI_MTIME = 4
ADBI_FI_HASHES = 5
ADBI_FI_TARGET = 6

ADBI_ACL_MODE = 1
ADBI_ACL_USER = 2
ADBI_ACL_GROUP = 3

ADBI_DEP_NAME = 1
ADBI_DEP_VERSION = 2
ADBI_DEP_MATCH = 3

# Field-rendering schema for the pkginfo object. Kept in declaration order
# so the rendered text is stable and easy to diff. Each entry is
# (field_index, key, kind) where kind is one of:
#   "str"  — utf-8 blob
#   "int"  — integer (possibly direct)
#   "hex"  — blob rendered as hex
#   "deps" — array of dependency objects
_PKGINFO_FIELDS = (
    (ADBI_PI_NAME, "name", "str"),
    (ADBI_PI_VERSION, "version", "str"),
    (ADBI_PI_DESCRIPTION, "description", "str"),
    (ADBI_PI_ARCH, "arch", "str"),
    (ADBI_PI_LICENSE, "license", "str"),
    (ADBI_PI_ORIGIN, "origin", "str"),
    (ADBI_PI_MAINTAINER, "maintainer", "str"),
    (ADBI_PI_URL, "url", "str"),
    (ADBI_PI_HASHES, "hashes", "hex"),
    (ADBI_PI_REPO_COMMIT, "repo-commit", "hex"),
    (ADBI_PI_BUILD_TIME, "build-time", "int"),
    (ADBI_PI_INSTALLED_SIZE, "installed-size", "int"),
    (ADBI_PI_FILE_SIZE, "file-size", "int"),
    (ADBI_PI_PROVIDER_PRIORITY, "provider-priority", "int"),
    (ADBI_PI_LAYER, "layer", "int"),
    (ADBI_PI_DEPENDS, "depends", "deps"),
    (ADBI_PI_PROVIDES, "provides", "deps"),
    (ADBI_PI_REPLACES, "replaces", "deps"),
    (ADBI_PI_INSTALL_IF, "install-if", "deps"),
    (ADBI_PI_RECOMMENDS, "recommends", "deps"),
)


class _AdbError(Exception):
    """Raised on any malformed-or-unsupported v3 input."""


def _decompress_outer(data):
    """Strip the 4-byte ADB./ADBd/ADBc envelope and return the inner bytes."""
    if len(data) < 4 or not data.startswith(b"ADB"):
        raise _AdbError("not an ADB v3 stream")
    magic, rest = data[:4], data[4:]
    if magic == _OUTER_MAGIC_NONE:
        return rest
    if magic == _OUTER_MAGIC_DEFLATE:
        # apk_istream_deflate => raw deflate (zlib window_bits = -15)
        return zlib.decompress(rest, -15)
    if magic == _OUTER_MAGIC_CSPEC:
        if len(rest) < 2:
            raise _AdbError("truncated ADBc header")
        alg, _level = rest[0], rest[1]
        payload = rest[2:]
        # alg 0 (ADB_COMP_NONE) means the body is uncompressed, matching
        # apk-tools' adb_comp.c — bare ADBc{alg=0} is valid input.
        if alg == 0:
            return payload
        if alg == 1:
            return zlib.decompress(payload, -15)
        if alg == 2:
            if zstandard is not None:
                return zstandard.ZstdDecompressor().decompress(payload)
            if _stdlib_zstd is not None:
                return _stdlib_zstd.decompress(payload)
            raise _AdbError(
                "zstd-compressed ADB stream but no zstd backend is "
                "available (install the 'zstandard' module, or use "
                "Python 3.14+)"
            )
        raise _AdbError(f"unknown ADB compression algorithm {alg}")
    raise _AdbError(f"unrecognised ADB outer magic {magic!r}")


class _AdbBlob:
    """Wraps the ADB block payload and exposes typed reads against it."""

    def __init__(self, payload):
        if len(payload) < 8:
            raise _AdbError("ADB block shorter than adb_hdr")
        self._buf = payload
        self._adb_compat_ver = payload[0]
        if self._adb_compat_ver != 0:
            raise _AdbError(
                f"unsupported adb_compat_ver {self._adb_compat_ver}"
            )
        # struct adb_hdr { u8, u8, u16, u32 root }; root lives at offset 4.
        (self.root,) = struct.unpack_from("<I", payload, 4)

    def _u32(self, offs):
        if offs < 0 or offs + 4 > len(self._buf):
            raise _AdbError(f"ADB read past end at offset {offs}")
        return struct.unpack_from("<I", self._buf, offs)[0]

    @staticmethod
    def tag_type(tag):
        return (tag & _TYPE_MASK) >> 28

    @staticmethod
    def tag_value(tag):
        return tag & _VALUE_MASK

    def read_int(self, tag):
        """Return the integer value of a numeric tag, or 0 if NULL/absent."""
        t = self.tag_type(tag)
        if t == _T_SPECIAL:
            # NULL counts as 0; TRUE/FALSE shouldn't appear in numeric slots.
            return 1 if self.tag_value(tag) == _SPEC_TRUE else 0
        if t == _T_INT:
            return self.tag_value(tag)
        if t == _T_INT32:
            return self._u32(self.tag_value(tag))
        if t == _T_INT64:
            offs = self.tag_value(tag)
            if offs + 8 > len(self._buf):
                raise _AdbError(f"INT64 read past end at offset {offs}")
            return struct.unpack_from("<Q", self._buf, offs)[0]
        raise _AdbError(f"expected integer tag, got type 0x{t:x}")

    def read_blob(self, tag):
        """Return raw bytes for a blob tag, or b'' for NULL/absent."""
        t = self.tag_type(tag)
        if t == _T_SPECIAL:
            return b""
        offs = self.tag_value(tag)
        if t == _T_BLOB8:
            if offs + 1 > len(self._buf):
                raise _AdbError(f"BLOB8 length past end at offset {offs}")
            length = self._buf[offs]
            start = offs + 1
        elif t == _T_BLOB16:
            if offs + 2 > len(self._buf):
                raise _AdbError(f"BLOB16 length past end at offset {offs}")
            length = struct.unpack_from("<H", self._buf, offs)[0]
            start = offs + 2
        elif t == _T_BLOB32:
            length = self._u32(offs)
            start = offs + 4
        else:
            raise _AdbError(f"expected blob tag, got type 0x{t:x}")
        end = start + length
        if end > len(self._buf):
            raise _AdbError(
                f"blob payload past end (start={start} length={length})"
            )
        return bytes(self._buf[start:end])

    def _container_slots(self, tag):
        """Return the (num_slots, base_offset) of an object or array.

        Mirrors apk-tools' adb_r_obj: ARRAY and OBJECT are structurally
        identical on the wire (count + N tags) and the schema decides which
        is which, so we accept either type tag here.
        """
        t = self.tag_type(tag)
        if t == _T_SPECIAL:
            return 0, 0
        if t not in (_T_OBJECT, _T_ARRAY):
            raise _AdbError(
                f"expected object/array tag, got type 0x{t:x}"
            )
        base = self.tag_value(tag)
        count = self._u32(base)
        if base + 4 * count > len(self._buf):
            raise _AdbError("container slots past end")
        return count, base

    def object_field(self, tag, field_index):
        """Return the tag of obj.field[field_index] (1-based), 0 if absent."""
        count, base = self._container_slots(tag)
        if field_index <= 0 or field_index >= count:
            return 0
        return self._u32(base + 4 * field_index)

    def array_len(self, tag):
        count, _ = self._container_slots(tag)
        return max(0, count - 1)

    def array_item(self, tag, index):
        """Return the tag of arr[index] (1-based)."""
        count, base = self._container_slots(tag)
        if index <= 0 or index >= count:
            raise _AdbError(f"array index {index} out of range (count={count})")
        return self._u32(base + 4 * index)


class _ParsedApkV3:
    """Result of parsing a v3 .apk: schema id, ADB tree, and DATA blocks."""

    def __init__(self, schema, adb, data_blocks):
        self.schema = schema
        self.adb = adb
        # List of (path_idx, file_idx, content_bytes) in file order.
        self.data_blocks = data_blocks


def _iter_blocks(stream):
    """Yield (type, payload_bytes) for each block in *stream*.

    Mirrors __adb_m_stream: read 4-byte type_size, expand to EXT if needed,
    consume payload, then skip alignment padding.
    """
    while True:
        head = stream.read(4)
        if not head:
            return
        if len(head) != 4:
            raise _AdbError("truncated block header")
        (type_size,) = struct.unpack("<I", head)
        type_bits = type_size >> 30
        if type_bits == _BLOCK_EXT:
            # Real type sits in low 30 bits; full header is 16 bytes.
            real_type = type_size & 0x3FFFFFFF
            tail = stream.read(12)
            if len(tail) != 12:
                raise _AdbError("truncated EXT block header")
            _reserved, x_size = struct.unpack("<IQ", tail)
            payload_len = x_size - 16
            hdr_len = 16
        else:
            real_type = type_bits
            payload_len = (type_size & 0x3FFFFFFF) - 4
            hdr_len = 4
        if payload_len < 0:
            raise _AdbError("negative block payload length")
        payload = stream.read(payload_len)
        if len(payload) != payload_len:
            raise _AdbError("truncated block payload")
        # Blocks are padded to 8-byte alignment.
        total = hdr_len + payload_len
        pad = (-total) & (_BLOCK_ALIGN - 1)
        if pad:
            stream.read(pad)
        yield real_type, payload


def _parse_apk_v3(path):
    try:
        return _parse_apk_v3_inner(path)
    except (zlib.error, struct.error) as exc:
        # Normalise low-level decompression / truncated-read errors so callers
        # only ever need to catch _AdbError to degrade gracefully.
        raise _AdbError(f"malformed v3 APK: {exc}") from exc


def _parse_apk_v3_inner(path):
    with open(path, "rb") as fh:
        outer = fh.read()
    inner = _decompress_outer(outer)
    if len(inner) < 8:
        raise _AdbError("ADB stream shorter than file header")
    magic, schema = struct.unpack_from("<II", inner, 0)
    if magic != _ADB_FORMAT_MAGIC:
        raise _AdbError(f"bad ADB format magic 0x{magic:x}")
    if schema == _SCHEMA_INDEX:
        # Indexes have no DATA blocks and are not what diffoscope users mean
        # by "an APK file"; treat as unsupported rather than half-handle it.
        raise _AdbError("ADB index files are not supported")
    if schema != _SCHEMA_PACKAGE:
        raise _AdbError(f"unknown ADB schema 0x{schema:x}")

    stream = io.BytesIO(inner[8:])
    adb_payload = None
    data_blocks = []
    seen_adb = False
    for block_type, payload in _iter_blocks(stream):
        if block_type == _BLOCK_ADB:
            if seen_adb:
                raise _AdbError("multiple ADB blocks in package")
            adb_payload = payload
            seen_adb = True
        elif block_type == _BLOCK_DATA:
            if len(payload) < 8:
                raise _AdbError("DATA block shorter than data_package header")
            path_idx, file_idx = struct.unpack_from("<II", payload, 0)
            data_blocks.append((path_idx, file_idx, bytes(payload[8:])))
        elif block_type == _BLOCK_SIG:
            # Signature verification is out of scope for diffoscope.
            pass
        else:
            raise _AdbError(f"unexpected block type {block_type}")
    if adb_payload is None:
        raise _AdbError("package has no ADB block")
    return _ParsedApkV3(schema, _AdbBlob(adb_payload), data_blocks)


# --- file materialisation -------------------------------------------------


def _safe_join(root, *parts):
    """Join under *root* and refuse anything that escapes via .. or symlinks."""
    joined = os.path.realpath(os.path.join(root, *parts))
    root_real = os.path.realpath(root)
    if joined != root_real and not joined.startswith(root_real + os.sep):
        raise _AdbError(f"path traversal attempt: {parts!r}")
    return joined


def _materialize(parsed, dest_dir):
    """Write the package's files into *dest_dir* using the ADB tree.

    Returns the list of relative member names that callers can hand back from
    Container.get_member_names. The order matches a fixed pre-order walk of
    paths→files (the same order DATA blocks were stored in).
    """
    adb = parsed.adb
    pkg = adb.root
    paths_tag = adb.object_field(pkg, ADBI_PKG_PATHS)
    num_paths = adb.array_len(paths_tag)

    members = []
    data_iter = iter(parsed.data_blocks)
    data_consumed = 0

    for path_idx in range(1, num_paths + 1):
        path_obj = adb.array_item(paths_tag, path_idx)
        dir_name = adb.read_blob(
            adb.object_field(path_obj, ADBI_DI_NAME)
        ).decode("utf-8", errors="replace")

        # Empty dir_name means the package root — no directory to create.
        if dir_name:
            dir_path = _safe_join(dest_dir, dir_name)
            os.makedirs(dir_path, exist_ok=True)

        files_tag = adb.object_field(path_obj, ADBI_DI_FILES)
        num_files = adb.array_len(files_tag)
        for file_idx in range(1, num_files + 1):
            file_obj = adb.array_item(files_tag, file_idx)
            file_name = adb.read_blob(
                adb.object_field(file_obj, ADBI_FI_NAME)
            ).decode("utf-8", errors="replace")
            rel_name = (
                os.path.join(dir_name, file_name) if dir_name else file_name
            )
            target_blob = adb.read_blob(
                adb.object_field(file_obj, ADBI_FI_TARGET)
            )
            size = adb.read_int(adb.object_field(file_obj, ADBI_FI_SIZE))
            abs_path = _safe_join(dest_dir, rel_name)

            if target_blob:
                # First two bytes encode the underlying mode (S_IFLNK,
                # S_IFBLK, S_IFCHR, S_IFIFO, ...). Anything that isn't a
                # symlink we write as a plain marker file so diffoscope can
                # still surface its presence.
                if len(target_blob) < 2:
                    raise _AdbError("FI_TARGET blob shorter than mode")
                mode = struct.unpack("<H", target_blob[:2])[0]
                rest = target_blob[2:]
                if mode == stat.S_IFLNK:
                    link_target = rest.decode("utf-8", errors="replace")
                    if os.path.lexists(abs_path):
                        os.unlink(abs_path)
                    os.symlink(link_target, abs_path)
                else:
                    # device/fifo — represent as an empty placeholder; the
                    # bytes carry the major/minor in LE u64 form, which we
                    # could surface separately if a real case demands it.
                    with open(abs_path, "wb"):
                        pass
                members.append(rel_name)
                continue

            if size == 0:
                with open(abs_path, "wb"):
                    pass
                members.append(rel_name)
                continue

            # Regular file with content — consume the next DATA block and
            # require it to refer back to this file (matches extract_v3.c).
            try:
                d_path_idx, d_file_idx, content = next(data_iter)
            except StopIteration:
                raise _AdbError(
                    f"no DATA block for paths[{path_idx}].files[{file_idx}] "
                    f"({rel_name!r})"
                )
            data_consumed += 1
            if (
                d_path_idx != path_idx
                or d_file_idx != file_idx
                or len(content) != size
            ):
                raise _AdbError(
                    f"DATA block mismatch at {rel_name!r}: header says "
                    f"({d_path_idx},{d_file_idx},{len(content)}) but tree "
                    f"says ({path_idx},{file_idx},{size})"
                )
            with open(abs_path, "wb") as out:
                out.write(content)
            members.append(rel_name)

    if data_consumed != len(parsed.data_blocks):
        raise _AdbError(
            f"package has {len(parsed.data_blocks)} DATA blocks but only "
            f"{data_consumed} were referenced by the file tree"
        )
    return members


# --- pkginfo rendering ----------------------------------------------------


def _render_dep(adb, dep_tag):
    name = adb.read_blob(adb.object_field(dep_tag, ADBI_DEP_NAME)).decode(
        "utf-8", errors="replace"
    )
    version = adb.read_blob(
        adb.object_field(dep_tag, ADBI_DEP_VERSION)
    ).decode("utf-8", errors="replace")
    match = adb.read_int(adb.object_field(dep_tag, ADBI_DEP_MATCH))
    if not version:
        return name
    # The numeric ``match`` field encodes which operator (=, <, >, ~, ...)
    # apk should apply. Rendering "<op>" generically keeps the textual diff
    # stable across schema additions without us having to track every bit.
    return f"{name} <{match}> {version}"


def _render_pkginfo(parsed):
    adb = parsed.adb
    pkg = adb.root
    info = adb.object_field(pkg, ADBI_PKG_PKGINFO)
    if info == 0:
        return ""
    out = []
    for field_idx, key, kind in _PKGINFO_FIELDS:
        tag = adb.object_field(info, field_idx)
        if tag == 0:
            continue
        if kind == "str":
            value = adb.read_blob(tag).decode("utf-8", errors="replace")
            if value:
                out.append(f"{key} = {value}")
        elif kind == "hex":
            value = adb.read_blob(tag)
            if value:
                out.append(f"{key} = {value.hex()}")
        elif kind == "int":
            value = adb.read_int(tag)
            if value:
                out.append(f"{key} = {value}")
        elif kind == "deps":
            n = adb.array_len(tag)
            for i in range(1, n + 1):
                out.append(f"{key} = {_render_dep(adb, adb.array_item(tag, i))}")
    return "\n".join(out) + ("\n" if out else "")


# --- diffoscope plumbing --------------------------------------------------


class AlpineApkV3Container(Archive):
    @property
    def path(self):
        return self._path

    def open_archive(self):
        try:
            self._parsed = _parse_apk_v3(self.source.path)
        except _AdbError as exc:
            raise ContainerExtractionError(self.source.path, exc)
        self._tmpdir = get_temporary_directory(suffix="alpine-apk-v3")
        logger.debug(
            "Extracting Alpine APK v3 %s to %s",
            self.source.name,
            self._tmpdir.name,
        )
        try:
            self._members = _materialize(self._parsed, self._tmpdir.name)
        except _AdbError as exc:
            raise ContainerExtractionError(self.source.path, exc)
        return self

    def close_archive(self):
        if hasattr(self, "_tmpdir"):
            self._tmpdir.cleanup()
            del self._tmpdir

    def get_member_names(self):
        return list(self._members)

    def get_member(self, member_name):
        return ArchiveMember(self, member_name)

    def extract(self, member_name, dest_dir):
        return os.path.join(self._tmpdir.name, member_name)

    @property
    def parsed(self):
        return self._parsed


class AlpineApkFile(File):
    DESCRIPTION = "Alpine APK packages"
    FILE_EXTENSION_SUFFIX = {".apk"}
    # All three v3 variants share this 3-byte prefix (ADB., ADBd, ADBc).
    # Combined with the .apk extension this is specific enough.
    FILE_TYPE_HEADER_PREFIX = b"ADB"
    CONTAINER_CLASSES = [AlpineApkV3Container]

    def compare_details(self, other, source=None):
        try:
            mine = _parse_apk_v3(self.path)
            theirs = _parse_apk_v3(other.path)
        except _AdbError as exc:
            self.add_comment(f"Failed to parse Alpine APK metadata: {exc}")
            return []
        pkginfo_diff = Difference.from_text(
            _render_pkginfo(mine),
            _render_pkginfo(theirs),
            self.path,
            other.path,
            source="pkginfo",
        )
        return [pkginfo_diff] if pkginfo_diff is not None else []
