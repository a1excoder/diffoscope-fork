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

import pytest
import subprocess

from diffoscope.config import Config
from diffoscope.comparators.artprofile import ArtProfileMetadataFile
from diffoscope.comparators.missing_file import MissingFile

from ..utils.data import load_fixture, get_data
from ..utils.tools import skip_unless_tools_exist, skip_unless_tool_is_at_least


baseline1 = load_fixture("baseline1.profm")
baseline2 = load_fixture("baseline2.profm")


def repro_apk_version():
    return (
        subprocess.check_output(["repro-apk", "--version"])
        .decode("utf-8")
        .split()[-1]
    )


def test_identification(baseline1):
    assert isinstance(baseline1, ArtProfileMetadataFile)


def test_no_differences(baseline1):
    difference = baseline1.compare(baseline1)
    assert difference is None


@pytest.fixture
def differences(baseline1, baseline2):
    return baseline1.compare(baseline2).details


def check_artprofile_differences(differences, expected_diff):
    assert differences[0].source1 == "repro-apk dump-baseline -v -- {}"
    assert differences[0].source2 == "repro-apk dump-baseline -v -- {}"
    assert expected_diff == differences[0].unified_diff


@skip_unless_tools_exist("repro-apk")
@skip_unless_tool_is_at_least("repro-apk", repro_apk_version, "0.2.0")
def test_differences(differences):
    expected_diff = get_data("artprofile_expected_diff")
    check_artprofile_differences(differences, expected_diff)


@skip_unless_tools_exist("repro-apk")
@skip_unless_tool_is_at_least("repro-apk", repro_apk_version, "0.2.0")
def test_compare_non_existing(monkeypatch, baseline1):
    monkeypatch.setattr(Config(), "new_file", True)
    difference = baseline1.compare(MissingFile("/nonexisting", baseline1))
    assert difference.source2 == "/nonexisting"
