"""A person's profile photo (the owner's UI note 7, approved 10 Dec).

New data per account (``spaces.photos``): uploaded and removed in My
account, JPEG, PNG or WebP of at most 5 MB, kept re-encoded as a small WebP
square -- the location and camera details stay behind. Served only to the
person, the admin and the people who share a space with them; anyone else
is told 404, as for a person with no photo. It goes with the account
(``people.delete_person``) and into the personal space's export.

Negative controls: a stranger is refused where a co-member is served, and a
file the re-encode did not touch would still carry its GPS tag.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from typing import Any

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from kazma_core.config_store import get_config_store  # noqa: E402
from kazma_core.spaces import identity, people, photos, scope  # noqa: E402
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID  # noqa: E402
from tests.test_person_colours import SARA, _add_account, _as, _sara_is_local, _shared  # noqa: E402

GPS_TAG = 0x8825


def _has_photo(account_id: str) -> bool:
    return photos.photo_path(account_id).is_file()


def _picture(fmt: str = "JPEG", size: tuple[int, int] = (640, 400), gps: bool = True) -> bytes:
    image = Image.new("RGB", size, (200, 40, 40))
    out = io.BytesIO()
    if gps and fmt in ("JPEG", "WEBP"):
        exif = Image.Exif()
        exif[GPS_TAG] = {1: "N", 2: (29.0, 22.0, 30.0)}
        exif[0x010F] = "PhoneMaker"  # the camera's make
        image.save(out, format=fmt, exif=exif.tobytes())
    else:
        image.save(out, format=fmt)
    return out.getvalue()


@pytest.fixture
def fresh(monkeypatch):
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    yield
    store.delete(identity.REGISTRY_KEY)


# ── the store ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_a_photo_is_kept_as_a_small_square_without_its_details(fmt: str) -> None:
    who = "pphoto-" + uuid.uuid4().hex[:6]
    raw = _picture(fmt)
    if fmt == "JPEG":
        assert GPS_TAG in Image.open(io.BytesIO(raw)).getexif()  # the control: the upload carries it
    try:
        assert photos.save_photo(who, raw)
        with Image.open(photos.photo_path(who)) as kept:
            assert kept.format == "WEBP" and kept.size == (photos.SIZE, photos.SIZE)
            assert not kept.getexif() and "exif" not in kept.info and "icc_profile" not in kept.info
        assert _has_photo(who) and photos.photo_version(who)
    finally:
        photos.remove_photo(who)
    assert not _has_photo(who) and photos.photo_version(who) == ""
    assert photos.remove_photo(who) is False


@pytest.mark.parametrize(("raw", "code"), [
    (b"", "photo_empty"),
    (b"GIF89a" + b"\x00" * 64, "photo_unreadable"),
    (b"not a picture at all", "photo_unreadable"),
])
def test_what_is_not_a_photo_is_refused(raw: bytes, code: str) -> None:
    with pytest.raises(photos.PhotoRefused) as refused:
        photos.save_photo("pphoto-x", raw)
    assert refused.value.code == code
    assert not _has_photo("pphoto-x")


def test_a_gif_a_big_file_and_a_huge_picture_are_refused(monkeypatch) -> None:
    out = io.BytesIO()
    Image.new("RGB", (8, 8)).save(out, format="GIF")
    with pytest.raises(photos.PhotoRefused) as gif:
        photos.save_photo("pphoto-x", out.getvalue())
    assert gif.value.code == "photo_format"
    with pytest.raises(photos.PhotoRefused) as big:
        photos.save_photo("pphoto-x", b"\xff" * (photos.MAX_BYTES + 1))
    assert big.value.code == "photo_too_large"
    monkeypatch.setattr(photos, "MAX_PIXELS", 100)
    with pytest.raises(photos.PhotoRefused) as huge:
        photos.save_photo("pphoto-x", _picture("PNG", (20, 20)))
    assert huge.value.code == "photo_too_large"
    assert not _has_photo("pphoto-x")


def test_an_account_id_never_becomes_a_path() -> None:
    path = photos.photo_path("../../etc/passwd")
    assert path.parent.name == photos.PHOTO_DIR_NAME and ".." not in path.name


# ── who may see it ──────────────────────────────────────────────────────


def test_the_person_the_admin_and_co_members_see_it_a_stranger_does_not(fresh) -> None:
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    _add_account("plina", "Lina", at="2026-12-03T00:00:00")
    _shared("team-photo", "psara", "plina")
    assert photos.may_see("psara", "psara")
    assert photos.may_see("plina", "psara")  # they share a space
    assert photos.may_see("pomar", "psara", admin=True)
    assert not photos.may_see("pomar", "psara")  # the control: no shared space
    assert not photos.may_see(None, "psara") and not photos.may_see("psara", "")


# ── the routes ──────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    with TestClient(create_app(), client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as made:
        yield made


OMAR = {"source": "session", "role": "operator", "user_id": "pomar", "actor": "login", "username": "Omar"}
LINA = {"source": "session", "role": "operator", "user_id": "plina", "actor": "login", "username": "Lina"}


def _locals(reg: dict[str, Any]) -> None:
    _sara_is_local(reg)
    for who in ("pomar", "plina"):
        reg["accounts"][who]["legacy_user_id"] = who


def test_upload_serve_and_remove_through_the_routes(client, fresh, monkeypatch) -> None:
    from kazma_ui import person_photo_api

    monkeypatch.setattr(scope, "_enforced", True)
    # An install with sign-in (without one, every request is the owner's).
    monkeypatch.setattr(person_photo_api, "_no_sign_in", lambda: False)
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    _add_account("plina", "Lina", at="2026-12-03T00:00:00")
    identity.update_registry(_locals)
    _shared("team-photo", "psara", "plina")
    try:
        _as(monkeypatch, SARA)
        assert client.get("/api/account/photo").json()["photo"] is False
        gif = io.BytesIO()
        Image.new("RGB", (8, 8)).save(gif, format="GIF")
        refused = client.post("/api/account/photo", files={"file": ("a.gif", gif.getvalue(), "image/gif")})
        assert (refused.status_code, refused.json()["error"]) == (400, "photo_format")
        saved = client.post("/api/account/photo", files={"file": ("me.jpg", _picture(), "image/jpeg")})
        assert saved.status_code == 200 and saved.json()["version"], saved.text
        mine = client.get("/api/account/photo").json()
        assert mine["photo"] is True and mine["account"] == "psara"
        own = client.get("/api/account/photos/psara")
        assert own.status_code == 200 and own.headers["content-type"] == "image/webp"
        assert "private" in own.headers["cache-control"]
        spaces = {s["id"]: s for s in client.get("/api/account/spaces").json()["spaces"]}
        assert {m["account"]: m["photo"] for m in spaces["team-photo"]["members"]}["psara"] == mine["version"]

        _as(monkeypatch, LINA)  # shares a space with Sara
        assert client.get("/api/account/photos/psara").status_code == 200
        _as(monkeypatch, OMAR)  # shares none: told what a missing photo is told
        stranger = client.get("/api/account/photos/psara")
        assert stranger.status_code == 404 and stranger.json()["error"] == "not_found"
        assert client.get("/api/account/photos/pnobody").status_code == 404
        # Omar cannot remove Sara's photo: his DELETE is his own.
        client.delete("/api/account/photo")
        assert _has_photo("psara")

        _as(monkeypatch, SARA)
        assert client.delete("/api/account/photo").json() == {"ok": True, "photo": False, "version": ""}
        assert client.get("/api/account/photos/psara").status_code == 404
    finally:
        photos.remove_photo("psara")


def test_the_upload_has_its_own_body_limit() -> None:
    from kazma_ui.body_limits import body_limit

    limit = body_limit("POST", "/api/account/photo")
    assert photos.MAX_BYTES < limit < photos.MAX_BYTES + 2 * 1024 * 1024


# ── it goes with the account, and with its space's export ────────────────


def test_a_deleted_person_s_photo_goes_and_their_space_s_export_carries_it(fresh, monkeypatch, tmp_path) -> None:
    from kazma_core.spaces import space_data

    monkeypatch.setattr(scope, "_enforced", True)
    person = people.create_person("photo-" + uuid.uuid4().hex[:6], "a-long-enough-password", by=OWNER_ACCOUNT_ID)
    photos.save_photo(person["id"], _picture())
    try:
        manifest = space_data.export_space(person["personal_space"], tmp_path / "space.zip")
        with zipfile.ZipFile(tmp_path / "space.zip") as zipped:
            assert "photo.webp" in zipped.namelist()
        assert manifest["files"] >= 1
        people.delete_person(person["id"], by=OWNER_ACCOUNT_ID)
        assert not _has_photo(person["id"])
    finally:
        photos.remove_photo(person["id"])
