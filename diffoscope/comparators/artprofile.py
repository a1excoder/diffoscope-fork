#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2023 FC Stegerman <flx@obfusk.net>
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

from diffoscope.tools import tool_required
from diffoscope.difference import Difference

from .utils.file import File
from .utils.command import Command


class ReproApkDumpBaseline(Command):
    @tool_required("repro-apk")
    def cmdline(self):
        return ["repro-apk", "dump-baseline", "-v", "--", self.path]


class ArtProfileFile(File):
    DESCRIPTION = "Android ART profile files"
    FILE_TYPE_HEADER_PREFIX = b"pro\x00"
    FILE_TYPE_RE = re.compile(r"^Android ART profile\b")
    FILE_EXTENSION_SUFFIX = {".prof"}

    def compare_details(self, other, source=None):
        return [
            Difference.from_operation(
                ReproApkDumpBaseline, self.path, other.path
            )
        ]


class ArtProfileMetadataFile(File):
    DESCRIPTION = "Android ART profile metadata files"
    FILE_TYPE_HEADER_PREFIX = b"prm\x00"
    FILE_TYPE_RE = re.compile(r"^Android ART profile metadata\b")
    FILE_EXTENSION_SUFFIX = {".profm"}

    def compare_details(self, other, source=None):
        return [
            Difference.from_operation(
                ReproApkDumpBaseline, self.path, other.path
            )
        ]
