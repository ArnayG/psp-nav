#!/usr/bin/env python3
"""Serve simulated GPS fixes to a PSP running GPSemu."""

import argparse
from bisect import bisect_right
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
import os
from pathlib import Path
import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import struct
import sys
import termios
import threading
import time
import tty
import xml.etree.ElementTree as ET


LOG = logging.getLogger(__name__)
GPS = struct.Struct("<6h2fI6f")
SAT_HEADER = struct.Struct("<2h")
SAT = struct.Struct("<BBhBBh")
MAX_SATS = 24
PACKET_SIZE = GPS.size + SAT_HEADER.size + MAX_SATS * SAT.size
EARTH_RADIUS = 6_371_008.8  # meters
SPEEDS = {"walk": 5.0, "bike": 18.0}  # km/h


@dataclass(frozen=True)
class Fix:
    lat: float
    lon: float
    alt: float = 0.0
    speed: float = 0.0  # km/h
    course: float = 0.0  # degrees clockwise from north


def satellite_list(count):
    if not 0 <= count <= MAX_SATS:
        raise ValueError(f"satellite count must be between 0 and {MAX_SATS}")
    entries = [
        SAT.pack(i + 1, 15 + i * 17 % 71, i * 137 % 360, 30 + i * 7 % 20, 1, 0)
        for i in range(count)
    ]
    return SAT_HEADER.pack(count, 0) + b"".join(entries) + bytes((MAX_SATS - count) * SAT.size)


def pack_packet(fix, hdop, satellites, timestamp=None):
    """Pack a fix and a prebuilt satellite list into a little-endian GPSemu Pck."""
    now = timestamp if timestamp is not None else datetime.now(timezone.utc)
    return GPS.pack(
        now.year, now.month, now.day, now.hour, now.minute, now.second,
        0.0, hdop, 1 | (2 << 8),  # quality, 3D mode, two zero padding bytes
        fix.lat, fix.lon, fix.alt, 0.0, fix.speed, fix.course,
    ) + satellites


def distance_and_course(start, end):
    lat1, lat2 = map(math.radians, (start.lat, end.lat))
    dlat = lat2 - lat1
    dlon = math.radians(math.remainder(end.lon - start.lon, 360))
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    distance = 2 * EARTH_RADIUS * math.asin(math.sqrt(min(1.0, a)))
    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return distance, math.degrees(math.atan2(y, x)) % 360


def move(start, distance, course):
    """Move a distance in meters along a great circle."""
    lat, lon, bearing = map(math.radians, (start.lat, start.lon, course))
    angle = distance / EARTH_RADIUS
    sin_lat = math.sin(lat) * math.cos(angle) + math.cos(lat) * math.sin(angle) * math.cos(bearing)
    dest_lat = math.asin(max(-1.0, min(1.0, sin_lat)))
    dest_lon = lon + math.atan2(
        math.sin(bearing) * math.sin(angle) * math.cos(lat),
        math.cos(angle) - math.sin(lat) * math.sin(dest_lat),
    )
    return math.degrees(dest_lat), math.remainder(math.degrees(dest_lon), 360)


def check_coordinates(lat, lon):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("latitude must be in [-90, 90] and longitude in [-180, 180]")


def read_gpx(path):
    root = ET.parse(path).getroot()
    if root.tag.split("}")[-1] != "gpx":
        raise ValueError("expected a GPX document")
    tracks = [segment.findall("{*}trkpt") for segment in root.findall("{*}trk/{*}trkseg")]
    routes = [route.findall("{*}rtept") for route in root.findall("{*}rte")]
    groups = []
    for elements in tracks if any(tracks) else routes:
        points = []
        for element in elements:
            try:
                lat, lon = float(element.attrib["lat"]), float(element.attrib["lon"])
                alt = float(element.findtext("{*}ele", "0"))
                check_coordinates(lat, lon)
                if not math.isfinite(alt) or abs(alt) > 3.4e38:
                    raise ValueError("elevation must fit in a finite float")
            except (KeyError, ValueError) as exc:
                raise ValueError(f"invalid GPX point: {exc}") from exc
            points.append(Fix(lat, lon, alt))
        if points:
            groups.append(points)
    return groups


@dataclass(frozen=True)
class Leg:
    start: Fix
    end: Fix
    distance: float
    course: float


class Replay:
    def __init__(self, path, speed):
        self.speed = speed
        self.legs = []
        self.ends = []
        total = 0.0
        for points in read_gpx(path):
            for start, end in zip(points, points[1:]):
                distance, course = distance_and_course(start, end)
                if distance > 0:
                    total += distance
                    self.legs.append(Leg(start, end, distance, course))
                    self.ends.append(total)
        if not self.legs:
            raise ValueError("GPX must contain at least one leg between distinct points")
        self.started = None
        self.lock = threading.Lock()

    def at(self, elapsed):
        distance = max(0.0, elapsed) * self.speed / 3.6
        index = bisect_right(self.ends, distance)
        if index == len(self.legs):
            return self.legs[-1].end

        leg = self.legs[index]
        along = distance - (self.ends[index - 1] if index else 0.0)
        if along == 0:
            return Fix(leg.start.lat, leg.start.lon, leg.start.alt, self.speed, leg.course)
        lat, lon = move(leg.start, along, leg.course)
        alt = leg.start.alt + (leg.end.alt - leg.start.alt) * along / leg.distance
        _, course = distance_and_course(Fix(lat, lon), leg.end)
        return Fix(lat, lon, alt, self.speed, course)

    def sample(self):
        with self.lock:
            now = time.monotonic()
            if self.started is None:
                self.started = now
            elapsed = now - self.started
        return self.at(elapsed)


class Joystick:
    bearings = {b"w": 0.0, b"a": 270.0, b"s": 180.0, b"d": 90.0}

    def __init__(self, fix):
        if not sys.stdin.isatty():
            raise ValueError("joystick mode requires an interactive terminal")
        self.fd = sys.stdin.fileno()
        self.fix = fix
        self.lock = threading.Lock()

    def poll(self):
        if not select.select([self.fd], [], [], 0)[0]:
            return
        keys = os.read(self.fd, 128)
        if not keys:
            raise KeyboardInterrupt
        for key in keys.lower():
            course = self.bearings.get(bytes((key,)))
            if course is None:
                continue
            with self.lock:
                lat, lon = move(self.fix, 5, course)
                self.fix = Fix(lat, lon, self.fix.alt, course=course)
            LOG.info("joystick %.6f, %.6f", lat, lon)

    def sample(self):
        with self.lock:
            return self.fix

    @contextmanager
    def keyboard(self):
        saved = termios.tcgetattr(self.fd)
        try:
            tty.setcbreak(self.fd)
            LOG.info("W/A/S/D move 5 m north/west/south/east. Ctrl-C stops the server.")
            yield
        finally:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, saved)


class ClientHandler(BaseRequestHandler):
    def handle(self):
        LOG.info("connect %s:%d", *self.client_address)
        try:
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.request.settimeout(5)
            # GPSemu can block in recv before it sends its first newline.
            self.request.sendall(self.server.packet())
            while True:
                try:
                    data = self.request.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    return
                for _ in range(data.count(b"\n")):
                    LOG.info("request %s:%d", *self.client_address)
                    self.request.sendall(self.server.packet())
        except OSError as exc:
            LOG.info("client socket %s:%d: %s", *self.client_address, exc)
        finally:
            LOG.info("disconnect %s:%d", *self.client_address)


class MockServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, sample, hdop=1.2, sats=8, poll_keyboard=None):
        self.sample = sample
        self.hdop = hdop
        self.satellites = satellite_list(sats)
        self.poll_keyboard = poll_keyboard
        super().__init__(address, ClientHandler)

    def packet(self):
        return pack_packet(self.sample(), self.hdop, self.satellites)

    def service_actions(self):
        if self.poll_keyboard is not None:
            self.poll_keyboard()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--gpx", type=Path, help="replay a GPX file")
    modes.add_argument("--fixed", nargs=2, type=float, metavar=("LAT", "LON"))
    modes.add_argument("--joystick", nargs=2, type=float, metavar=("LAT", "LON"))
    parser.add_argument("--pace", choices=SPEEDS, default="walk", help="GPX pace (default: walk)")
    parser.add_argument("--port", type=int, default=52380, help="TCP port (default: 52380)")
    parser.add_argument("--bind", default="0.0.0.0", help="IPv4 bind address (default: 0.0.0.0)")
    parser.add_argument("--hdop", type=float, default=1.2, help="horizontal dilution (default: 1.2)")
    parser.add_argument("--sats", type=int, default=8, help="satellite count, 0–24 (default: 8)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    try:
        if not 0 <= args.port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if not 0 < args.hdop <= 3.4e38:
            raise ValueError("HDOP must be positive and fit in a finite float")
        keyboard = nullcontext()
        poll_keyboard = None
        if args.gpx is not None:
            sample = Replay(args.gpx, SPEEDS[args.pace]).sample
        else:
            lat, lon = args.fixed or args.joystick
            check_coordinates(lat, lon)
            fix = Fix(lat, lon)
            if args.joystick is not None:
                joystick = Joystick(fix)
                sample = joystick.sample
                keyboard = joystick.keyboard()
                poll_keyboard = joystick.poll
            else:
                def sample():
                    return fix

        with MockServer((args.bind, args.port), sample, args.hdop, args.sats, poll_keyboard) as server:
            LOG.info("listening on %s:%d", *server.server_address)
            with keyboard:
                server.serve_forever(poll_interval=0.05 if poll_keyboard else 0.5)
    except KeyboardInterrupt:
        LOG.info("server stopped")
    except (OSError, ValueError, ET.ParseError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
