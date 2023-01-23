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


class AndroGuardAXML(Command):
    @tool_required("androguard")
    def cmdline(self):
        return ["androguard", "axml", "--", self.path]


class AndroidBinaryXMLFile(File):
    DESCRIPTION = "Android binary XML files"
    FILE_TYPE_HEADER_PREFIX = b"\x03\x00\x08\x00"
    FILE_TYPE_RE = re.compile(r"^Android binary XML\b")
    FILE_EXTENSION_SUFFIX = {".xml"}

    def compare_details(self, other, source=None):
        return [
            Difference.from_operation(AndroGuardAXML, self.path, other.path)
        ]
