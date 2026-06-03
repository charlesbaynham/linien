# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Linien is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Linien.  If not, see <http://www.gnu.org/licenses/>.

from linien_server.transmission_lock import evaluate_locked_state, should_engage

THRESHOLD = 0.5
HYSTERESIS = 0.1
DELAY = 2.0
GRACE = 5.0
LOWER = THRESHOLD - HYSTERESIS  # 0.4


def test_should_engage():
    assert should_engage(0.6, THRESHOLD)
    assert should_engage(0.5, THRESHOLD)
    assert not should_engage(0.49, THRESHOLD)


def _evaluate(level, confirmed, below_since, now, engage_time=0.0):
    return evaluate_locked_state(
        level,
        confirmed,
        below_since,
        now,
        threshold=THRESHOLD,
        hysteresis=HYSTERESIS,
        delay=DELAY,
        engage_time=engage_time,
        grace=GRACE,
    )


def test_becomes_confirmed_when_transmission_rises():
    # right after engaging, transmission rises above the threshold -> confirmed
    action, confirmed, below_since = _evaluate(
        0.7, confirmed=False, below_since=None, now=1.0, engage_time=0.0
    )
    assert action == "hold"
    assert confirmed is True
    assert below_since is None


def test_gives_up_if_lock_never_catches():
    # transmission stays low and the grace period elapses -> release (retry search)
    action, confirmed, _ = _evaluate(
        0.1, confirmed=False, below_since=None, now=GRACE + 0.1, engage_time=0.0
    )
    assert action == "release"
    assert confirmed is False


def test_waits_within_grace_period():
    action, confirmed, _ = _evaluate(
        0.1, confirmed=False, below_since=None, now=GRACE - 0.1, engage_time=0.0
    )
    assert action == "hold"
    assert confirmed is False


def test_stays_locked_above_lower_threshold():
    # between lower threshold and threshold: still considered locked (hysteresis)
    action, confirmed, below_since = _evaluate(
        0.45, confirmed=True, below_since=None, now=10.0
    )
    assert action == "hold"
    assert confirmed is True
    assert below_since is None


def test_brief_dropout_does_not_release():
    # drops below lower threshold, but recovers before `delay` -> no release
    action, _, below_since = _evaluate(0.3, confirmed=True, below_since=None, now=10.0)
    assert action == "hold"
    assert below_since == 10.0

    # recovers shortly after
    action, _, below_since = _evaluate(0.6, confirmed=True, below_since=10.0, now=11.0)
    assert action == "hold"
    assert below_since is None


def test_sustained_dropout_releases_after_delay():
    # stays below lower threshold for longer than `delay` -> release
    action, _, below_since = _evaluate(0.2, confirmed=True, below_since=None, now=10.0)
    assert action == "hold"
    assert below_since == 10.0

    action, _, _ = _evaluate(0.2, confirmed=True, below_since=10.0, now=10.0 + DELAY)
    assert action == "release"
