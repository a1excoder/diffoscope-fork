#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2017-2020 Chris Lamb <lamby@debian.org>
# Copyright ©      2023 Kevin Ernst <ernstki@mail.uc.edu>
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


class Tika(Command):
    @tool_required("tika")
    def cmdline(self):
        return ("tika", self.path)


class XlsxFile(File):
    DESCRIPTION = "Microsoft Excel .xlsx files"
    FILE_TYPE_RE = re.compile(r"^Microsoft Excel 2007+\b")

    def compare_details(self, other, source=None):
        return [
            Difference.from_operation(
                Tika, self.path, other.path, source="tika"
            )
        ]
