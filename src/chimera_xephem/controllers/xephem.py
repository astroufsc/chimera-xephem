# SPDX-FileCopyrightText: 2006-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller that mirrors the telescope position to/from XEphem via FIFOs."""

import os
import time
from select import select

from chimera.core.chimeraobject import ChimeraObject
from chimera.util.coord import Coord
from chimera.util.position import Position


class XEphem(ChimeraObject):
    __config__ = {
        "telescope": "/Telescope/0",
        "fifo_dir": "/usr/local/share/xephem/fifos",
        "position_update_frequency": 0,
    }

    def __init__(self):
        ChimeraObject.__init__(self)

        self._in_fifo = None
        self._out_fifo = None
        self._telescope = None

        self.error = False

    def __start__(self):
        if self["position_update_frequency"] != 0:
            self.log.debug(
                f"Setting position update frequency to "
                f"{self['position_update_frequency']:3.2f} Hz"
            )
            self.set_hz(self["position_update_frequency"])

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

    def control(self):
        ra, dec = self._get_tel().get_position_ra_dec()
        self._update_slew_position(ra, dec, None)
        return True

    def _get_tel(self):
        return self._telescope

    def _update_slew_position(self, ra, dec, status):
        if status is not None:
            self.log.info(f"Updated telescope position with status {status}")

        try:
            # force non-blocking open
            fd = os.open(self._out_fifo, os.O_WRONLY | os.O_NONBLOCK)
            out_fifo = os.fdopen(fd, "w")

            mark = (
                f"RA:{Coord.from_h(ra).radian:.3f} Dec:{Coord.from_d(dec).radian:.3f}"
            )
            self.log.info(f"Updating sky marker: {mark}")

            out_fifo.write(mark)
            out_fifo.flush()

        except OSError as e:
            # ENXIO (no such device or address): XEphem closed
            if e.errno == 6:
                self.log.info("Not updating marker. XEphem is closed.")
            else:
                self.log.error(f"Error updating sky marker: {e}")
        except Exception as e:
            self.log.error(f"Error updating sky marker: {e}")

    def __main__(self):
        tel = self._get_tel()
        tel.slew_complete += self.get_proxy()._update_slew_position

        ra, dec = tel.get_position_ra_dec()
        self._update_slew_position(ra, dec, None)

        # From man(7) fifo: The FIFO must be opened on both ends (reading and
        # writing) before data can be passed. Normally, opening the FIFO blocks
        # until the other end is opened also.

        # force non-blocking open
        fd = os.open(self._in_fifo, os.O_RDONLY | os.O_NONBLOCK)
        in_fifo = os.fdopen(fd, "r")

        while not self._loop_abort.is_set():
            ret = select([in_fifo], [], [], 0)

            # timeout
            if not any(ret):
                time.sleep(1)
                continue

            try:
                edb = in_fifo.readline()

                # writer not connected (XEphem closed)
                if not edb:
                    time.sleep(1)
                    continue

                edb = edb.split(",")

                ra = edb[2].split("|")[0].strip()
                dec = edb[3].split("|")[0].strip()

                target = Position.from_ra_dec(ra, dec)
                self.log.info(f"XEphem FIFO changed: slewing to {target}")
                self._get_tel().slew_to_ra_dec(target.ra.hour, target.dec.deg)
            except (ValueError, IndexError):
                self.log.exception("Cannot convert XEphem EDB to Position.")
                continue
            except Exception:
                self.log.exception("Something wrong...")
