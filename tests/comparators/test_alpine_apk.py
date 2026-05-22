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

import os

import pytest

from diffoscope.comparators.alpine_apk import AlpineApkFile

from ..utils.data import data, init_file

# Drop two real Alpine v3 packages here to exercise the parser end-to-end.
# Anything from an Alpine v3.21+ repo will do; small leaf packages produce
# the most readable diffs.
_FIXTURE_1 = "alpine_apk_v3_1.apk"
_FIXTURE_2 = "alpine_apk_v3_2.apk"


def _have_fixture(name):
    return os.path.isfile(data(name))


needs_fixtures = pytest.mark.skipif(
    not (_have_fixture(_FIXTURE_1) and _have_fixture(_FIXTURE_2)),
    reason=(
        f"Alpine v3 APK fixtures not present "
        f"({_FIXTURE_1}, {_FIXTURE_2} under tests/data/)"
    ),
)


@pytest.fixture
def apk1():
    return init_file(data(_FIXTURE_1))


@pytest.fixture
def apk2():
    return init_file(data(_FIXTURE_2))


@needs_fixtures
def test_identification(apk1):
    assert isinstance(apk1, AlpineApkFile)


@needs_fixtures
def test_no_differences(apk1):
    assert apk1.compare(apk1) is None


@needs_fixtures
def test_pkginfo_diff_present(apk1, apk2):
    diff = apk1.compare(apk2)
    assert diff is not None
    # compare_details surfaces the pkginfo block; container differences
    # follow it. We don't pin exact contents here — that's what the fixtures
    # are for once they're checked in.
    sources = [d.source1 for d in diff.details]
    assert "pkginfo" in sources
