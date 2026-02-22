#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2020, 2025 Chris Lamb <lamby@debian.org>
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


class H5dump(Command):
    @tool_required("h5dump")
    def cmdline(self):
        return ["h5dump", self.path]

    def filter(self, line):
        # Strip absolute `HDF5 "/path/to/filename.db"`
        return re.sub(
            r"^(HDF5) \"[^\"]+\"", "\\1", line.decode("utf-8")
        ).encode("utf-8")


class Hdf5File(File):
    DESCRIPTION = "Hierarchical Data Format database"
    FILE_TYPE_RE = re.compile(r"^Hierarchical Data Format \(version 5\) data")

    def compare_details(self, other, source=None):
        return [Difference.from_command(H5dump, self.path, other.path)]
