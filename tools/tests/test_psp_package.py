"""scripts/psp_package.py: the release package keeps listed campuses and the private overlay, drops hidden ones."""
import importlib.util
import json
from pathlib import Path, PurePosixPath

import pytest

SPEC = importlib.util.spec_from_file_location(
    "psp_package", Path(__file__).resolve().parents[2] / "scripts" / "psp_package.py")
pkg = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pkg)


def put(path, obj=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(obj, (dict, list)):
        path.write_text(json.dumps(obj))
    else:
        path.write_bytes(obj)


def zone(root, zid, **extra):
    put(root / "zones" / zid / "zone.json", {"id": zid, "origin": [10, 20], **extra})
    put(root / "zones" / zid / "chunks.pak")
    put(root / "zones" / zid / "height.bin")


def region(root, rid, bbox):
    put(root / "regions" / rid / "region.json", {"id": rid, "bbox": bbox})
    put(root / "regions" / rid / "tiles.pak")


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    for name in ("config.ini", "world/world.bin", "textures/default.ptx", "textures/world.ptx",
                 "models/vehicles.json", "models/mercedes_190d.pnmd", "sim/stanford.gpx"):
        put(d / name)
    put(d / "manifest.json", {"format": 1, "regions": ["paloalto", "u_mit", "u_shared"],
                              "zones": ["stanford", "u_mit", "u_yale"]})
    region(d, "paloalto", [-123, 37, -122, 38])
    region(d, "u_mit", [-72, 42, -71, 43])
    region(d, "u_shared", [19, 9, 21, 11])
    zone(d, "stanford", region="paloalto")
    zone(d, "u_mit", category="university", region="u_mit")
    zone(d, "u_yale", category="university", region="u_yale")
    put(d / "universities.json", {"format": 1, "universities": [
        {"id": "stanford", "zone": "stanford", "region": "paloalto"},
        {"id": "mit", "zone": "u_mit", "region": "u_mit", "listed": False},
        {"id": "yale", "zone": "u_yale", "region": "u_shared", "listed": False},
        {"id": "maponly", "listed": False}]})
    p = d / "private"
    put(p / "manifest.json", {"format": 1, "regions": [], "zones": ["home"]})
    put(p / "landmarks.json", {"landmarks": []})
    zone(p, "home", vehicles=[{"model": "mercedes_190d", "variant": "home"}])   # origin in u_shared's bbox
    put(p / "models" / "mercedes_190d_home.pnmd")
    put(p / "sim" / "home.gpx")
    return d


def names(plan):
    return {f.as_posix() for f in plan.files}


def test_listed_drops_hidden_campuses_and_keeps_homes(data):
    plan = pkg.install_files(data)
    files = names(plan)
    assert plan.dropped_zones == ["u_mit", "u_yale"]
    assert plan.dropped_regions == ["u_mit"]          # u_shared holds the home zone, so the app keeps it
    assert not any(f.startswith(("zones/u_", "regions/u_mit")) for f in files)
    assert {"zones/stanford/chunks.pak", "regions/paloalto/tiles.pak", "regions/u_shared/tiles.pak",
            "private/zones/home/chunks.pak", "private/models/mercedes_190d_home.pnmd",
            "private/sim/home.gpx", "private/landmarks.json", "universities.json"} <= files
    staged = json.loads(plan.manifest_bytes)
    assert staged["zones"] == ["stanford"] and staged["regions"] == ["paloalto", "u_shared"]


def test_public_never_ships_private_files(data):
    for campuses in ("listed", "all"):
        plan = pkg.install_files(data, campuses, private=False)
        assert not any(f.parts[0] == "private" for f in plan.files)
        assert not plan.private


def test_all_keeps_every_campus(data):
    plan = pkg.install_files(data, "all")
    assert plan.manifest_bytes is None and not plan.dropped_zones
    assert {"zones/u_mit/chunks.pak", "zones/u_yale/chunks.pak"} <= names(plan)


def test_stage_writes_filtered_manifest_and_prunes(data, tmp_path):
    eboot = tmp_path / "EBOOT.PBP"
    eboot.write_bytes(b"pbp")
    stick = tmp_path / "stick"
    stick.mkdir()
    game = stick / "PSP" / "GAME" / "PSPNAV"
    pkg.stage(eboot, data, stick, False, "all")
    assert (game / "data/zones/u_mit/chunks.pak").is_file()
    put(game / "data/user/favorites.json", {"keep": 1})
    pkg.stage(eboot, data, stick, False, "listed", prune=True)
    assert not (game / "data/zones/u_mit").exists()
    assert (game / "data/user/favorites.json").is_file()
    assert json.loads((game / "data/manifest.json").read_text())["zones"] == ["stanford"]
    pkg.stage(eboot, data, stick, True, "listed")   # verify-only reads the staged manifest back
    with pytest.raises(ValueError, match="private overlay"):
        pkg.stage(eboot, data, stick, False, "listed", private=False)   # old home files still on the stick
    pkg.stage(eboot, data, stick, False, "listed", private=False, prune=True)
    assert not (game / "data/private").exists()
    assert PurePosixPath("data/private/manifest.json").as_posix() not in (game / "SHA256SUMS.txt").read_text()


def test_preview_file_parsing(tmp_path):
    f = tmp_path / "preview_campuses.txt"
    assert pkg.read_preview(f) == []                                  # no file: no preview tier
    f.write_text("# my campuses\nmit\n\n  yale  # half done\nmit\n")
    assert pkg.read_preview(f) == ["mit", "yale"]
    f.write_text("mit\nYale\n")
    with pytest.raises(ValueError, match="bad campus id"):
        pkg.read_preview(f)
    f.write_text("a" * pkg.PREVIEW_ID + "\n")                       # the app would skip it: refuse instead
    with pytest.raises(ValueError, match="bad campus id"):
        pkg.read_preview(f)
    f.write_text("".join(f"c{i}\n" for i in range(pkg.PREVIEW_MAX + 1)))
    with pytest.raises(ValueError, match="at most"):
        pkg.read_preview(f)


def test_personal_preview_packs_those_campuses_and_writes_the_config(data):
    plan = pkg.install_files(data, "listed", True, ["mit"])
    files = names(plan)
    assert plan.dropped_zones == ["u_yale"] and plan.dropped_regions == []
    assert {"zones/u_mit/chunks.pak", "regions/u_mit/tiles.pak"} <= files and "zones/u_yale/chunks.pak" not in files
    assert json.loads(plan.manifest_bytes)["zones"] == ["stanford", "u_mit"]
    cfg = plan.staged(PurePosixPath("config.ini")).decode()
    assert cfg.endswith("\n[campuses]\npreview = mit\n")
    assert pkg.install_files(data).config_bytes is None              # no preview: data/config.ini as is
    one = pkg.sizes(Path(data / "config.ini"), data, plan)[1]
    two = pkg.sizes(Path(data / "config.ini"), data, pkg.install_files(data))[1]
    assert one > two                                                 # --size counts the preview packs


def test_public_refuses_the_preview(data):
    with pytest.raises(ValueError, match="public"):
        pkg.install_files(data, "listed", False, ["mit"])
    plan = pkg.install_files(data, "listed", False)
    assert plan.config_bytes is None and "zones/u_mit/chunks.pak" not in names(plan)


def test_stage_preview_config(data, tmp_path):
    eboot = tmp_path / "EBOOT.PBP"
    eboot.write_bytes(b"pbp")
    stick = tmp_path / "stick"
    stick.mkdir()
    game = stick / "PSP" / "GAME" / "PSPNAV"
    pkg.stage(eboot, data, stick, False, "listed", preview=["mit", "yale"])
    assert (game / "data/zones/u_yale/chunks.pak").is_file()
    assert (game / "data/config.ini").read_text().endswith("preview = mit,yale\n")
    pkg.stage(eboot, data, stick, True, "listed", preview=["mit", "yale"])   # verify-only checks the staged config
    pkg.stage(eboot, data, stick, False, "listed", private=False, prune=True)
    assert (game / "data/config.ini").read_bytes() == (data / "config.ini").read_bytes()
    assert not (game / "data/zones/u_mit").exists()


def test_cli_public_with_preview_is_refused(data, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["psp_package.py", str(tmp_path / "EBOOT.PBP"), "--public", "--preview",
                                     str(tmp_path / "p.txt"), "--size"])
    with pytest.raises(SystemExit):
        pkg.main()
    assert "never includes the personal preview" in capsys.readouterr().err


def test_preview_only_zone_in_personal_packages(data):
    manifest = json.loads((data / "manifest.json").read_text())
    manifest["zones"].append("campus_lidar")
    put(data / "manifest.json", manifest)
    zone(data, "campus_lidar", category="university", region="paloalto", listed=False, travel_only=True)
    asset = "zones/campus_lidar/chunks.pak"
    assert asset not in names(pkg.install_files(data))
    assert asset in names(pkg.install_files(data, preview=["campus_lidar"]))
    for campuses in ("listed", "all"):
        plan = pkg.install_files(data, campuses, private=False)
        assert "campus_lidar" not in json.loads(plan.manifest_bytes)["zones"]
        assert asset not in names(plan)
