# SPDX-FileCopyrightText: 2008-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller that mirrors the telescope position to/from XEphem via FIFOs."""

import errno
import os
import time

from chimera.core.chimeraobject import ChimeraObject
from chimera.util.coord import Coord
from chimera.util.position import Position


class XEphem(ChimeraObject):
    __config__ = {
        "telescope": "/Telescope/0",
        "fifo_dir": "/usr/local/share/xephem/fifos",
        # also push the telescope position this often (Hz); 0 = only after slews
        "position_update_frequency": 0,
    }

    def __init__(self):
        ChimeraObject.__init__(self)

        self._in_fifo = None
        self._out_fifo = None
        self._in_fd = None
        self._buffer = b""
        self._telescope = None
        self._subscribed = False
        self._last_marker = 0.0

    def __start__(self):
        frequency = self["position_update_frequency"]
        if frequency:
            self.log.debug(f"Setting position update frequency to {frequency:3.2f} Hz")
            # the loop also polls the FIFO, so never slower than the default
            self.set_hz(max(self.get_hz(), frequency))

        self._telescope = self.get_proxy(self["telescope"])

        self._out_fifo = os.path.join(self["fifo_dir"], "xephem_in_fifo")
        self._in_fifo = os.path.join(self["fifo_dir"], "xephem_loc_fifo")

        for fifo in [self._in_fifo, self._out_fifo]:
            if not os.path.exists(fifo):
                try:
                    os.mkfifo(fifo, 0o666)
                except OSError:
                    self.log.exception("Couldn't create XEphem FIFOs.")
                    raise

        # non-blocking, so the open does not wait for XEphem to open its end
        self._in_fd = os.open(self._in_fifo, os.O_RDONLY | os.O_NONBLOCK)
        self._buffer = b""

    def __stop__(self):
        if self._subscribed:
            try:
                self._telescope.slew_complete -= self.get_proxy()._update_slew_position
            except Exception:
                self.log.exception("Could not unsubscribe from slew_complete.")
            self._subscribed = False
        if self._in_fd is not None:
            os.close(self._in_fd)
            self._in_fd = None

    def control(self):
        if not self._subscribed:
            # here rather than in __start__: the telescope may start after us
            self._telescope.slew_complete += self.get_proxy()._update_slew_position
            self._subscribed = True
            self._send_position()

        for line in self._read_lines():
            self._slew_to_edb(line)

        frequency = self["position_update_frequency"]
        if frequency and time.monotonic() - self._last_marker >= 1.0 / frequency:
            self._send_position()
        return True

    def _read_lines(self):
        try:
            chunk = os.read(self._in_fd, 4096)
        except BlockingIOError:
            return []  # XEphem is connected but sent nothing
        if not chunk:
            self._buffer = b""  # no writer: XEphem is closed
            return []
        # XEphem may split a line across writes: keep the tail for next time
        *lines, self._buffer = (self._buffer + chunk).split(b"\n")
        return [line.decode(errors="replace") for line in lines if line.strip()]

    def _slew_to_edb(self, edb):
        try:
            fields = edb.split(",")
            ra = fields[2].split("|")[0].strip()
            dec = fields[3].split("|")[0].strip()
            target = Position.from_ra_dec(ra, dec)
        except (ValueError, IndexError):
            self.log.error(f"Cannot convert XEphem EDB to Position: {edb!r}")
            return

        self.log.info(f"XEphem FIFO changed: slewing to {target}")
        try:
            self._telescope.slew_to_ra_dec(target.ra.hour, target.dec.deg)
        except Exception:
            self.log.exception(f"Slew to {target} failed.")

    def _send_position(self):
        ra, dec = self._telescope.get_position_ra_dec()
        self._update_slew_position(ra, dec, None)

    def _update_slew_position(self, ra, dec, status):
        self._last_marker = time.monotonic()
        if status is not None:
            self.log.info(f"Updated telescope position with status {status}")

        mark = f"RA:{Coord.from_h(ra).radian:.3f} Dec:{Coord.from_d(dec).radian:.3f}"
        try:
            # non-blocking, so a closed XEphem raises instead of hanging
            fd = os.open(self._out_fifo, os.O_WRONLY | os.O_NONBLOCK)
            with os.fdopen(fd, "w") as out_fifo:
                out_fifo.write(mark)
            self.log.debug(f"Updated sky marker: {mark}")
        except OSError as e:
            if e.errno == errno.ENXIO:
                self.log.debug("Not updating marker. XEphem is closed.")
            else:
                self.log.error(f"Error updating sky marker: {e}")
