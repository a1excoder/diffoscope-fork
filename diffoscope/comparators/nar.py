#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2014-2015 Jérémy Bobbio <lunar@debian.org>
# Copyright © 2015-2020 Chris Lamb <lamby@debian.org>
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

import re
import os.path
import logging
import subprocess

from diffoscope.difference import Difference
from diffoscope.tools import tool_required
from diffoscope.tempfiles import get_temporary_directory
from .binary import FilesystemFile
from .directory import FilesystemDirectory
from .symlink import Symlink

from .utils.command import Command
from .utils.file import File
from .utils.archive import Archive, ArchiveMember

logger = logging.getLogger(__name__)


class NarMember(ArchiveMember):
    @property
    def path(self):
        # Use our extracted version and also avoid creating a temporary
        # directory per-file in ArchiveMember.path.
        return self.container._contents


class NarDirectory(FilesystemDirectory, NarMember):
    def __init__(self, archive):
        NarMember.__init__(self, archive, "contents")
        FilesystemDirectory.__init__(
            self,
            archive._contents
        )


class NarSymlink(Symlink, NarMember):
    def __init__(self, archive, destination):
        NarMember.__init__(self, archive, "contents")
        self._destination = destination

    @property
    def symlink_destination(self):
        return self._destination


class NarContainer(Archive):
    def open_archive(self):
        return True

    def close_archive(self):
        pass

    def get_member(self, member_name):
        self.ensure_unpacked()
        return self._member

    def extract(self, member_name, dest_dir):
        # Ignore destdir argument and use our unpacked path
        self.ensure_unpacked()
        return self._member

    def get_member_names(self):
        self.ensure_unpacked()
        return ["contents"]

    def ensure_unpacked(self):
        if hasattr(self, "_contents"):
            return

        self._temp_dir_object = get_temporary_directory(suffix="nar")
        self._contents = os.path.join(self._temp_dir_object.name, "contents")

        logger.debug("nar extracting to %s", self._contents)

        self._process = subprocess.run(
            ["guix", "archive", "-x", self._contents],
            input=open(self.source.path, "rb").read(),
            capture_output=True,
            check=True
        )

        if os.path.isdir(self._contents):
            val = NarDirectory(self)
        elif os.path.islink(self._contents):
            val = NarSymlink(self, os.readlink(self._contents))
        else:
            val = NarMember(self, "contents")

        self._member = val


class NarFile(File):
    DESCRIPTION = "nar files"
    CONTAINER_CLASSES = [NarContainer]

    FALLBACK_FILE_TYPE_HEADER_PREFIX = (
      len('nix-archive-1').to_bytes(8, byteorder="little") +
      b'nix-arch'
    )
