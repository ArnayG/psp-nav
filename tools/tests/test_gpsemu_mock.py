from datetime import datetime, timezone
import math
import socket
import struct
import threading

import pytest

from tools import gpsemu_mock as mock


FIX = mock.Fix(37.5, -122.25, 32.5, 18.0, 270.0)
TIMESTAMP = datetime(2026, 12, 5, 13, 14, 15, tzinfo=timezone.utc)


def test_packet_layout():
    packet = mock.pack_packet(FIX, 1.25, mock.satellite_list(2), TIMESTAMP)
    assert (mock.GPS.size, mock.SAT_HEADER.size, mock.SAT.size) == (48, 4, 8)
    assert len(packet) == mock.PACKET_SIZE == 244
    assert struct.unpack_from("<6h", packet, 0) == (2026, 12, 5, 13, 14, 15)
    assert struct.unpack_from("<ff", packet, 12) == (0.0, 1.25)
    assert packet[20:24] == b"\x01\x02\x00\x00"
    assert struct.unpack_from("<6f", packet, 24) == (37.5, -122.25, 32.5, 0.0, 18.0, 270.0)
    assert struct.unpack_from("<hh", packet, 48) == (2, 0)
    assert struct.unpack_from("<BBhBBh", packet, 52) == (1, 15, 0, 30, 1, 0)
    assert struct.unpack_from("<BBhBBh", packet, 60) == (2, 32, 137, 37, 1, 0)
    assert packet[68:] == bytes(22 * 8)


@pytest.mark.parametrize("count", [0, 8, 24])
def test_packet_round_trip(count):
    fix = mock.Fix(37.4275, -122.1697, 29.7, 5.1, 33.6)
    packet = mock.pack_packet(fix, 1.2, mock.satellite_list(count), TIMESTAMP)
    gps = mock.GPS.unpack_from(packet)
    recovered = mock.Fix(*gps[9:12], *gps[13:15])
    assert (recovered.lat, recovered.lon, recovered.alt, recovered.speed, recovered.course) == pytest.approx(
        (fix.lat, fix.lon, fix.alt, fix.speed, fix.course)
    )
    assert gps[7] == pytest.approx(1.2)
    assert gps[8] == 513
    assert mock.SAT_HEADER.unpack_from(packet, 48) == (count, 0)
    entries = list(mock.SAT.iter_unpack(packet[52:]))
    ids = set()
    for sat_id, elevation, azimuth, snr, used, reserved in entries[:count]:
        assert 1 <= sat_id <= 32
        assert 0 <= elevation <= 90
        assert 0 <= azimuth < 360
        assert 20 <= snr <= 55
        assert (used, reserved) == (1, 0)
        ids.add(sat_id)
    assert len(ids) == count
    assert entries[count:] == [(0, 0, 0, 0, 0, 0)] * (24 - count)


def test_loopback(caplog):
    caplog.set_level("INFO", logger=mock.__name__)
    with mock.MockServer(("127.0.0.1", 0), lambda: FIX, hdop=1.25, sats=5) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            with (
                socket.create_connection(server.server_address, timeout=2) as first,
                socket.create_connection(server.server_address, timeout=2) as second,
                first.makefile("rb") as first_stream,
                second.makefile("rb") as second_stream,
            ):
                def check_fix(stream):
                    packet = stream.read(244)
                    assert len(packet) == 244
                    assert struct.unpack_from("<f", packet, 16) == (1.25,)
                    assert packet[20:24] == b"\x01\x02\x00\x00"
                    assert struct.unpack_from("<ff", packet, 24) == (FIX.lat, FIX.lon)
                    assert struct.unpack_from("<h", packet, 48) == (5,)

                check_fix(first_stream)
                check_fix(second_stream)
                first.sendall(b"\n")
                check_fix(first_stream)
                first.shutdown(socket.SHUT_WR)
                assert first_stream.read(1) == b""

                second.sendall(b"\n\n")
                check_fix(second_stream)
                check_fix(second_stream)
                second.shutdown(socket.SHUT_WR)
                assert second_stream.read(1) == b""
        finally:
            server.shutdown()
            worker.join(timeout=2)
    messages = [record.getMessage().split()[0] for record in caplog.records]
    assert messages.count("connect") == 2
    assert messages.count("request") == 3
    assert messages.count("disconnect") == 2


@pytest.mark.parametrize(("pace", "speed"), [("walk", 5), ("bike", 18)])
def test_gpx_interpolation(tmp_path, pace, speed):
    gpx = tmp_path / "track.gpx"
    gpx.write_text(
        """<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">
          <trk><trkseg>
            <trkpt lat="0" lon="0"><ele>10</ele></trkpt>
            <trkpt lat="0" lon="0.001"><ele>20</ele></trkpt>
            <trkpt lat="0" lon="0.001"><ele>20</ele></trkpt>
            <trkpt lat="0.001" lon="0.001"><ele>30</ele></trkpt>
          </trkseg></trk>
        </gpx>""",
        encoding="utf-8",
    )
    one_leg_seconds = math.radians(0.001) * 6_371_008.8 / (speed / 3.6)
    replay = mock.Replay(gpx, mock.SPEEDS[pace])
    east = replay.at(one_leg_seconds / 2)
    assert (east.lat, east.lon, east.alt) == pytest.approx((0, 0.0005, 15))
    assert (east.speed, east.course) == pytest.approx((speed, 90))
    north = replay.at(one_leg_seconds * 1.5)
    assert (north.lat, north.lon, north.alt) == pytest.approx((0.0005, 0.001, 25))
    assert north.speed == pytest.approx(speed)
    assert math.remainder(north.course, 360) == pytest.approx(0, abs=1e-7)
    assert replay.at(one_leg_seconds * 3) == mock.Fix(0.001, 0.001, 30)
