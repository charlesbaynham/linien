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

import logging
import pickle
from time import time
from typing import Optional, Tuple

import numpy as np
from linien_common.common import AutolockMode, check_plot_data
from linien_server.parameters import Parameters

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

# Conversion between raw ADC counts and volts, matching the GUI plot (`V = 8192`).
COUNTS_PER_VOLT = 8192

# Transmission lock states (mirrors `parameters.transmission_lock_state`).
STATE_DISABLED = 0
STATE_SEARCHING = 1
STATE_LOCKED = 2


def should_engage(monitor_max_volts: float, threshold: float) -> bool:
    """While searching, engage once the (peak) monitor signal exceeds the threshold."""
    return monitor_max_volts >= threshold


def evaluate_locked_state(
    level: float,
    confirmed: bool,
    below_since: Optional[float],
    now: float,
    *,
    threshold: float,
    hysteresis: float,
    delay: float,
    engage_time: float,
    grace: float,
) -> Tuple[str, bool, Optional[float]]:
    """
    Decide what to do while the lock is (supposed to be) engaged.

    This is the pure decision logic of the transmission lock, kept free of any I/O so
    it can be unit-tested. It returns ``(action, confirmed, below_since)`` where
    ``action`` is either ``"hold"`` (keep the lock) or ``"release"`` (disengage).

    - Before the lock is *confirmed* (i.e. we have seen the monitor signal rise above
      the threshold at least once after engaging), we wait up to ``grace`` seconds for
      the sweep to reach the target position and catch the line. If it never does, we
      give up and release so that the search can be retried.
    - Once confirmed, the lock is only released after the monitor signal has stayed
      below ``threshold - hysteresis`` continuously for ``delay`` seconds. Brief
      dropouts reset the timer.
    """
    lower = threshold - hysteresis

    if not confirmed:
        if level >= threshold:
            return "hold", True, None
        if now - engage_time > grace:
            return "release", False, None
        return "hold", False, None

    if level < lower:
        if below_since is None:
            below_since = now
        if now - below_since >= delay:
            return "release", confirmed, below_since
        return "hold", confirmed, below_since

    return "hold", confirmed, None


class TransmissionLock:
    """
    Transmission-gated lock.

    A simple state machine that engages / disengages the lock based on whether the
    ``monitor_signal`` (e.g. the transmission of an optical cavity, fed into the second
    fast input) crosses a threshold:

    - While *searching*, the fast output sweeps. Once the monitor signal exceeds
      ``transmission_lock_threshold``, the lock is engaged at the sweep position of the
      transmission peak (reusing the FPGA ``SimpleAutolock`` target mechanism, which
      freezes the fast output there).
    - While *locked*, the monitor signal is watched continuously. If it drops below
      ``transmission_lock_threshold - transmission_lock_hysteresis`` for longer than
      ``transmission_lock_delay`` seconds, the lock is released: the slow output (e.g. a
      coarse piezo) holds at its last value while the fast output resumes its full
      configured sweep, ready to re-acquire.
    """

    def __init__(self, control, parameters: Parameters) -> None:
        self.control = control
        self.parameters = parameters

        self._data_listener_added = False
        self._confirmed = False
        self._below_since: Optional[float] = None
        self._engage_time = 0.0
        self._grace = 5.0

    def run(self) -> None:
        """Start searching: make sure we are sweeping over the full configured range."""
        logger.info("Starting transmission lock")
        self._confirmed = False
        self._below_since = None
        self._engage_time = 0.0
        # wait a few sweep periods (but at least a few seconds) for the lock to catch
        self._grace = max(5.0, 2 * self.parameters.transmission_lock_delay.value)

        self.parameters.transmission_lock_hold_slow.value = False
        self.parameters.transmission_lock_state.value = STATE_SEARCHING
        self.control.exposed_start_sweep()
        self.add_data_listener()

    def add_data_listener(self) -> None:
        if not self._data_listener_added:
            self._data_listener_added = True
            self.parameters.to_plot.add_callback(self.react_to_new_spectrum)

    def remove_data_listener(self) -> None:
        self._data_listener_added = False
        self.parameters.to_plot.remove_callback(self.react_to_new_spectrum)

    def react_to_new_spectrum(self, plot_data: bytes) -> None:
        if self.parameters.pause_acquisition.value:
            return

        if plot_data is None or not self.parameters.transmission_lock_enabled.value:
            return

        plot_data_unpickled = pickle.loads(plot_data)
        if plot_data_unpickled is None:
            return

        is_locked = self.parameters.lock.value
        if not check_plot_data(is_locked, plot_data_unpickled):
            return

        monitor_signal = plot_data_unpickled.get("monitor_signal")
        if monitor_signal is None:
            # No monitor signal available (e.g. dual-channel mode). The transmission
            # lock requires the cavity transmission on the second fast input.
            return
        monitor_signal = np.asarray(monitor_signal)

        threshold = self.parameters.transmission_lock_threshold.value
        hysteresis = self.parameters.transmission_lock_hysteresis.value
        delay = self.parameters.transmission_lock_delay.value
        now = time()

        try:
            if not is_locked:
                if self.parameters.transmission_lock_state.value != STATE_SEARCHING:
                    self.parameters.transmission_lock_state.value = STATE_SEARCHING
                monitor_max = float(np.max(monitor_signal)) / COUNTS_PER_VOLT
                if should_engage(monitor_max, threshold):
                    self._engage(self._peak_to_target_position(monitor_signal))
            else:
                level = float(np.mean(monitor_signal)) / COUNTS_PER_VOLT
                action, self._confirmed, self._below_since = evaluate_locked_state(
                    level,
                    self._confirmed,
                    self._below_since,
                    now,
                    threshold=threshold,
                    hysteresis=hysteresis,
                    delay=delay,
                    engage_time=self._engage_time,
                    grace=self._grace,
                )
                if action == "release":
                    self._disengage()
        except Exception:
            logger.exception("Error while handling new spectrum in transmission lock")
            self.exposed_stop()

    def _peak_to_target_position(self, monitor_signal: np.ndarray) -> int:
        """
        Map the index of the transmission peak in the acquired sweep to a sweep-value
        target position (the units of ``autolock_target_position``: 0 is the sweep
        centre, the sweep spans +-``sweep_amplitude`` * 8191).

        NOTE: this assumes the acquired trace maps linearly onto the up-ramp of the
        sweep. Depending on the sweep speed / triggering this mapping may need
        calibration on real hardware.
        """
        n = len(monitor_signal)
        idx = int(np.argmax(monitor_signal))
        frac = (idx / (n - 1)) if n > 1 else 0.5  # 0 .. 1
        amplitude = self.parameters.sweep_amplitude.value
        target = int(round((2 * frac - 1) * amplitude * 8191))
        return max(-8191, min(8191, target))

    def _engage(self, target_position: int) -> None:
        logger.info(
            "Transmission threshold exceeded, engaging lock at %d", target_position
        )
        self._confirmed = False
        self._below_since = None
        self._engage_time = time()
        self.parameters.transmission_lock_state.value = STATE_LOCKED
        # use the FPGA SimpleAutolock target mechanism: the lock engages (and the fast
        # output freezes) once the sweep crosses `target_position`.
        self.parameters.autolock_mode.value = AutolockMode.SIMPLE
        self.parameters.autolock_target_position.value = int(target_position)
        self.control.exposed_write_registers()
        self.control.exposed_start_lock()

    def _disengage(self) -> None:
        logger.info("Transmission lost, disengaging lock (slow output held)")
        self._confirmed = False
        self._below_since = None
        self.parameters.transmission_lock_state.value = STATE_SEARCHING
        # hold the slow output at its last value while the fast output resumes sweeping
        self.parameters.transmission_lock_hold_slow.value = True
        try:
            self.control.exposed_start_sweep()
        finally:
            self.parameters.transmission_lock_hold_slow.value = False

    def exposed_stop(self) -> None:
        """Stop the transmission lock (called e.g. when the user disables it)."""
        logger.info("Stopping transmission lock")
        self.remove_data_listener()
        self.parameters.transmission_lock_state.value = STATE_DISABLED
        self.parameters.transmission_lock_hold_slow.value = False
        self.parameters.task.value = None
