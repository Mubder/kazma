"""Tests for image generation tool via pollinations.ai.

Covers:
  - basic generation with mocked HTTP
  - empty prompt validation
  - long prompt validation (>1000 chars)
  - invalid dimension validation
  - URL encoding correctness
  - file creation on disk
"""

from __future__ import annotations

import urllib.parse
import pytest

from kazma_core.tools.image_gen import (
    MAX_HEIGHT,
    MAX_PROMPT_CHARS,
    MAX_WIDTH,
    MIN_DIMENSION,
    _slugify,
    _validate_dimensions,
    generate_image,
)

# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def fake_fetch(monkeypatch):
    """Answer the backend's download (the pinned path, ``fetch_public``) with
    a small PNG and record the URLs it was asked for."""
    from types import SimpleNamespace

    import kazma_core.web_acquire.http as acquisition_http

    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100  # minimal PNG header + padding
    urls: list[str] = []

    async def _fetch_public(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(
            response=SimpleNamespace(status_code=200, content=fake_png, headers={}),
            text="", url=url, truncated=False,
        )

    monkeypatch.setattr(acquisition_http, "fetch_public", _fetch_public)
    return SimpleNamespace(urls=urls)


@pytest.fixture
def temp_image_dir(tmp_path, monkeypatch):
    """Redirect IMAGE_DIR to a temp path so tests don't write to real kazma-data."""
    import kazma_core.tools.image_gen as mod

    monkeypatch.setattr(mod, "IMAGE_DIR", tmp_path / "images")
    return tmp_path / "images"


# ═══════════════════════════════════════════════════════════════════
# Unit tests — helpers
# ═══════════════════════════════════════════════════════════════════


class TestSlugify:
    def test_basic(self):
        assert _slugify("a cat wearing sunglasses") == "a-cat-wearing-sunglasses"

    def test_special_chars(self):
        assert _slugify("Hello!!! World???") == "hello-world"

    def test_empty_fallback(self):
        assert _slugify("!!!") == "image"

    def test_truncation(self):
        long = "a" * 200
        result = _slugify(long)
        assert len(result) <= 60


class TestValidateDimensions:
    def test_valid(self):
        assert _validate_dimensions(1024, 1024) is None

    def test_below_minimum(self):
        err = _validate_dimensions(32, 32)
        assert err is not None
        assert f"at least {MIN_DIMENSION}" in err

    def test_width_exceeds_max(self):
        err = _validate_dimensions(2000, 1024)
        assert err is not None
        assert str(MAX_WIDTH) in err

    def test_height_exceeds_max(self):
        err = _validate_dimensions(1024, 2000)
        assert err is not None
        assert str(MAX_HEIGHT) in err

    def test_non_integer(self):
        err = _validate_dimensions("abc", 512)  # type: ignore[arg-type]
        assert err is not None
        assert "must be integers" in err


# ═══════════════════════════════════════════════════════════════════
# Integration tests — generate_image
# ═══════════════════════════════════════════════════════════════════


class TestGenerateImageBasic:
    """Test 1: Basic generation with mocked HTTP."""

    @pytest.mark.asyncio
    async def test_generates_and_saves_image(self, fake_fetch, temp_image_dir):
        result = await generate_image("a sunset over mountains", width=512, height=512)

        assert "Image generated successfully" in result
        assert "Description: a sunset over mountains" in result
        assert "512x512" in result
        assert "Saved to:" in result
        # Verify file was actually written
        files = list(temp_image_dir.glob("*.png"))
        assert len(files) == 1
        assert files[0].suffix == ".png"
        assert files[0].stat().st_size > 0


class TestGenerateImageEmptyPrompt:
    """Test 2: Empty prompt returns clear error."""

    @pytest.mark.asyncio
    async def test_empty_string(self):
        result = await generate_image("")
        assert result.startswith("Error: No prompt provided")

    @pytest.mark.asyncio
    async def test_whitespace_only(self):
        result = await generate_image("   ")
        assert result.startswith("Error: No prompt provided")


class TestGenerateImageLongPrompt:
    """Test 3: Prompt exceeding max length is rejected."""

    @pytest.mark.asyncio
    async def test_too_long(self):
        long_prompt = "x" * (MAX_PROMPT_CHARS + 1)
        result = await generate_image(long_prompt)
        assert "Error: Prompt too long" in result
        assert str(MAX_PROMPT_CHARS) in result

    @pytest.mark.asyncio
    async def test_at_limit_accepted(self, fake_fetch, temp_image_dir):
        exact_prompt = "x" * MAX_PROMPT_CHARS
        result = await generate_image(exact_prompt, width=64, height=64)
        assert "Image generated successfully" in result


class TestGenerateImageInvalidDimensions:
    """Test 4: Invalid dimensions rejected before any HTTP call."""

    @pytest.mark.asyncio
    async def test_width_too_large(self):
        result = await generate_image("a cat", width=2000, height=512)
        assert "Error" in result
        assert str(MAX_WIDTH) in result

    @pytest.mark.asyncio
    async def test_height_too_large(self):
        result = await generate_image("a cat", width=512, height=2000)
        assert "Error" in result
        assert str(MAX_HEIGHT) in result

    @pytest.mark.asyncio
    async def test_too_small(self):
        result = await generate_image("a cat", width=32, height=32)
        assert "Error" in result
        assert f"at least {MIN_DIMENSION}" in result


class TestGenerateImageUrlEncoding:
    """Test 5: Prompt is correctly URL-encoded in the request URL."""

    @pytest.mark.asyncio
    async def test_special_characters_encoded(self, fake_fetch, temp_image_dir):
        result = await generate_image("sunset & moon? #vibe!", width=256, height=256)

        assert "Image generated successfully" in result
        # Verify the URL was built with encoded prompt
        called_url = fake_fetch.urls[-1]

        # The prompt should appear encoded, not raw
        assert "sunset" in urllib.parse.unquote(called_url)
        assert "&" not in called_url.split("?")[0]  # & should be encoded as %26
        assert urllib.parse.quote("sunset & moon? #vibe!", safe="") in called_url

    @pytest.mark.asyncio
    async def test_unicode_characters_encoded(self, fake_fetch, temp_image_dir):
        result = await generate_image("caf\u00e9 \u4e2d\u6587", width=256, height=256)

        assert "Image generated successfully" in result
        called_url = fake_fetch.urls[-1]
        # Unicode should be percent-encoded
        decoded = urllib.parse.unquote(called_url)
        assert "caf\u00e9 \u4e2d\u6587" in decoded


class TestGenerateImageFileCreation:
    """Test 6: Generated image is saved to disk with correct naming."""

    @pytest.mark.asyncio
    async def test_file_naming(self, fake_fetch, temp_image_dir):
        result = await generate_image("a friendly robot", width=128, height=128)

        assert "Image generated successfully" in result
        files = list(temp_image_dir.glob("*.png"))
        assert len(files) == 1

        filename = files[0].name
        # Pattern: {timestamp}_{slug}.png
        assert "_" in filename
        parts = filename.rsplit("_", 1)
        assert parts[0].isdigit(), f"Expected timestamp prefix, got {parts[0]}"
        assert "friendly-robot" in parts[1]

    @pytest.mark.asyncio
    async def test_description_parameter(self, fake_fetch, temp_image_dir):
        result = await generate_image(
            "a complex prompt about something",
            width=256,
            height=256,
            description="Minimalist logo design",
        )
        assert "Description: Minimalist logo design" in result

    @pytest.mark.asyncio
    async def test_description_falls_back_to_prompt(self, fake_fetch, temp_image_dir):
        result = await generate_image("watercolor landscape painting", width=256, height=256)
        assert "Description: watercolor landscape painting" in result

    @pytest.mark.asyncio
    async def test_multiple_generations_unique_filenames(self, fake_fetch, temp_image_dir):
        await generate_image("first image", width=64, height=64)
        # Small delay so timestamp differs
        import asyncio

        await asyncio.sleep(0.1)
        await generate_image("second image", width=64, height=64)

        files = list(temp_image_dir.glob("*.png"))
        assert len(files) == 2
        assert files[0].name != files[1].name


# ═══════════════════════════════════════════════════════════════════
# What the backend made, read from its bytes (2026-12-18)
# ═══════════════════════════════════════════════════════════════════
#
# Live: asked for 1024x1024, pollinations answered a 768x768 JPEG; the tool
# said "Dimensions: 1024x1024" and saved it as ``.png``. The answer now says
# the format and size the picture's own header holds, and the file is saved
# under that format's extension.


def _jpeg(width: int, height: int) -> bytes:
    """A small JPEG's header: start, a JFIF segment, a baseline frame of
    *width* x *height*, end. Enough for a reader of the frame header."""
    jfif = b"\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    frame = (b"\xff\xc0" + (17).to_bytes(2, "big") + b"\x08" + height.to_bytes(2, "big")
             + width.to_bytes(2, "big") + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01")
    return b"\xff\xd8" + jfif + frame + b"\xff\xd9"


def _png(width: int, height: int) -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + width.to_bytes(4, "big")
            + height.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00" + b"\x00" * 4)


class _StubBackend:
    """A provider that makes what it makes, whatever it was asked for."""

    name = "pollinations"

    def __init__(self, picture: bytes) -> None:
        self.picture = picture
        self.asked: list[tuple[int, int]] = []

    async def generate(self, prompt, width, height):
        self.asked.append((width, height))
        return self.picture


@pytest.fixture
def stub_backend(monkeypatch, temp_image_dir):
    from kazma_core.tools.image_backends import router

    def install(picture: bytes) -> _StubBackend:
        backend = _StubBackend(picture)
        monkeypatch.setattr(router, "get_backend", lambda provider: backend)
        return backend

    return install


@pytest.mark.asyncio
async def test_a_smaller_jpeg_is_reported_and_saved_as_what_it_is(stub_backend, temp_image_dir):
    backend = stub_backend(_jpeg(768, 512))
    result = await generate_image("a harbour at dusk", width=1024, height=1024)
    assert backend.asked == [(1024, 1024)]
    assert "Format:      JPEG" in result
    assert "Dimensions:  768x512 (asked 1024x1024)" in result
    assert "1024x1024\n" not in result
    saved = list(temp_image_dir.glob("*"))
    assert [p.suffix for p in saved] == [".jpg"], saved
    assert saved[0].read_bytes() == _jpeg(768, 512)
    assert str(saved[0]) in result


@pytest.mark.asyncio
async def test_a_png_of_the_asked_size_says_so_plainly(stub_backend, temp_image_dir):
    stub_backend(_png(512, 256))
    result = await generate_image("a banner", width=512, height=256)
    assert "Format:      PNG" in result and "Dimensions:  512x256\n" in result
    assert [p.suffix for p in temp_image_dir.glob("*")] == [".png"]


@pytest.mark.asyncio
async def test_bytes_that_are_no_picture_are_not_saved_as_one(stub_backend, temp_image_dir):
    stub_backend(b"<html><body>rate limited</body></html>")
    result = await generate_image("a harbour at dusk", width=512, height=512)
    assert result.startswith("Error:") and "not a picture" in result
    assert not temp_image_dir.exists() or list(temp_image_dir.glob("*")) == []


@pytest.mark.parametrize("data, facts", [
    (_jpeg(768, 768), ("jpeg", (768, 768))),
    (_png(1024, 1536), ("png", (1024, 1536))),
    (b"GIF89a" + (300).to_bytes(2, "little") + (200).to_bytes(2, "little") + b"\x00" * 8, ("gif", (300, 200))),
    (b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00" + (639).to_bytes(3, "little")
     + (479).to_bytes(3, "little"), ("webp", (640, 480))),
    (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, ("png", None)),  # a header that does not say
    (b"\xff\xd8\xff\xe0" + b"\x00" * 64, ("jpeg", None)),
    (b"%PDF-1.7", None),
])
def test_picture_facts_reads_each_format_from_its_header(data, facts):
    from kazma_core.tools.image_gen import _picture_facts

    assert _picture_facts(data) == facts


def test_control_the_asked_size_is_not_the_measured_one():
    """Negative control: the request the live bug reported is not what the
    picture's header holds."""
    from kazma_core.tools.image_gen import _picture_facts

    assert _picture_facts(_jpeg(768, 768))[1] != (1024, 1024)
