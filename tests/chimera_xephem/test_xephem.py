# SPDX-FileCopyrightText: 2008-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""XEphem against FakeTelescope and real FIFOs in a temp dir; no XEphem needed."""

import math
import os
import random
import re
import threading
import time

import pytest
from chimera.core.bus import Bus
from chimera.core.manager import Manager
from chimera.core.site import Site
from chimera.instruments.faketelescope import FakeTelescope
from chimera.util.coord import Coord

from chimera_xephem.controllers.xephem import XEphem

pytestmark = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")

MARKER = re.compile(r"RA:(-?\d+\.\d+) Dec:(-?\d+\.\d+)")


class FakeXEphem:
    """Both ends XEphem holds: it writes EDB lines and reads position markers."""

    def __init__(self, fifo_dir):
        self.fifo_dir = fifo_dir
        # created here so the marker end can be open before the controller starts
        os.mkfifo(fifo_dir / "xephem_in_fifo")
        os.mkfifo(fifo_dir / "xephem_loc_fifo")
        self.markers_fd = os.open(
            fifo_dir / "xephem_in_fifo", os.O_RDONLY | os.O_NONBLOCK
        )
        self.loc_fd = None
        self.received = []

    def connect(self):
        # the controller holds the read end by now, so this does not block
        self.loc_fd = os.open(self.fifo_dir / "xephem_loc_fifo", os.O_WRONLY)

    def send(self, data):
        os.write(self.loc_fd, data)

    def markers(self):
        try:
            data = os.read(self.markers_fd, 65536).decode()
        except BlockingIOError:
            data = ""
        self.received += [(float(ra), float(dec)) for ra, dec in MARKER.findall(data)]
        return self.received

    def wait_for_marker(self, ra_hours, dec_deg, timeout=20):
        expected = (Coord.from_h(ra_hours).radian, Coord.from_d(dec_deg).radian)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for marker in self.markers():
                if marker == pytest.approx(expected, abs=2e-3):
                    return marker
            time.sleep(0.2)
        raise AssertionError(f"no marker at {expected}; got {self.received}")

    def close(self):
        for fd in (self.markers_fd, self.loc_fd):
            if fd is not None:
                os.close(fd)


def sexagesimal(value, sign=True):
    d, rest = divmod(abs(value) * 3600, 3600)
    m, sec = divmod(rest, 60)
    prefix = ("-" if value < 0 else "+") if sign else ""
    return f"{prefix}{int(d):02d}:{int(m):02d}:{sec:04.1f}"


def overhead(site, name, hours_west=0.0, degrees_north=15.0):
    """An EDB line for a star near the meridian now, so FakeTelescope will slew."""
    ra = (math.degrees(site.lst_in_rads()) / 15 - hours_west) % 24
    dec = site.latitude_in_degs() + degrees_north
    line = f"{name},f|S,{sexagesimal(ra, sign=False)},{sexagesimal(dec)},5.0,2000\n"
    return line.encode(), ra, dec


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def manager(site):
    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    bus_thread = threading.Thread(target=bus.run_forever, daemon=True)
    bus_thread.start()
    assert bus._bus_started.wait(5)
    manager = Manager(bus, site=site)
    yield manager
    manager.shutdown()
    bus.shutdown()
    bus_thread.join(timeout=10)


@pytest.fixture
def xephem(tmp_path):
    fake = FakeXEphem(tmp_path)
    yield fake
    fake.close()


def start(manager, xephem, **config):
    manager.add_class(FakeTelescope, "fake")
    manager.add_class(
        XEphem,
        "xephem",
        {"telescope": "/FakeTelescope/fake", "fifo_dir": str(xephem.fifo_dir)} | config,
    )
    xephem.connect()
    return manager.get_proxy("/FakeTelescope/fake")


def assert_pointing(telescope, ra_hours, dec_deg):
    assert telescope.get_position_ra_dec() == pytest.approx(
        (ra_hours, dec_deg), abs=1e-3
    )


def test_slews_to_the_object_xephem_sends(manager, site, xephem):
    telescope = start(manager, xephem)
    edb, ra, dec = overhead(site, "Target")
    xephem.send(edb)
    # the marker XEphem draws comes from slew_complete, in radians
    xephem.wait_for_marker(ra, dec)
    assert_pointing(telescope, ra, dec)


def test_line_split_across_writes(manager, site, xephem):
    telescope = start(manager, xephem)
    edb, ra, dec = overhead(site, "Split", hours_west=1, degrees_north=5)
    xephem.send(edb[:20])
    time.sleep(1.5)  # several control() cycles see only the first half
    xephem.send(edb[20:])
    xephem.wait_for_marker(ra, dec)
    assert_pointing(telescope, ra, dec)


def test_position_update_frequency_pushes_markers(manager, xephem):
    start(manager, xephem, position_update_frequency=4)
    time.sleep(2.5)
    assert len(xephem.markers()) >= 5


def test_without_position_updates_only_the_first_marker(manager, xephem):
    start(manager, xephem)
    time.sleep(2.5)
    assert len(xephem.markers()) == 1


def test_still_slews_after_a_restart(manager, site, xephem):
    telescope = start(manager, xephem)
    manager.stop("/XEphem/xephem")
    manager.start("/XEphem/xephem")
    edb, ra, dec = overhead(site, "Target")
    xephem.send(edb)
    xephem.wait_for_marker(ra, dec)
    assert_pointing(telescope, ra, dec)


def test_bad_edb_line_is_skipped(manager, site, xephem):
    telescope = start(manager, xephem)
    edb, ra, dec = overhead(site, "Target")
    xephem.send(b"not an edb line\n" + edb)
    xephem.wait_for_marker(ra, dec)
    assert_pointing(telescope, ra, dec)
