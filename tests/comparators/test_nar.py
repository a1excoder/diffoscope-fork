#
# diffoscope: in-depth comparison of files, archives, and directories
#
# Copyright © 2022 Chris Lamb <lamby@debian.org>
# Copyright © 2022 Christopher Baines <mail@cbaines.net>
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

import pytest

from diffoscope.config import Config
from diffoscope.comparators.nar import NarFile

from ..utils.data import load_fixture, get_data
from ..utils.nonexisting import assert_non_existing
from ..utils.tools import skip_unless_tools_exist


nar1 = load_fixture("test1.nar")
nar2 = load_fixture("test2.nar")
nar3 = load_fixture("test3.nar")
nar4 = load_fixture("test4.nar")


def test_identification(nar1):
    assert isinstance(nar1, NarFile)


def test_no_differences(nar1):
    difference = nar1.compare(nar1)
    assert difference is None


@pytest.fixture
def differencesA(nar1, nar2):
    return nar1.compare(nar2).details


@pytest.fixture
def differencesB(nar3, nar4):
    return nar3.compare(nar4).details


@skip_unless_tools_exist("guix")
def test_text_file(differencesA):
    assert differencesA[1].source1 == "dir/text"
    assert differencesA[1].source2 == "dir/text"
    expected_diff = get_data("text_ascii_expected_diff")
    assert differencesA[1].unified_diff == expected_diff


@skip_unless_tools_exist("guix")
def test_symlinks(differencesB):
    assert differencesB[2].source1 == "dir/link"
    assert differencesB[2].source2 == "dir/link"
    assert differencesB[2].comment == "symlink"
    expected_diff = get_data("symlink_expected_diff")
    assert differencesB[2].unified_diff == expected_diff
