"""No CI job pulls an image straight from Docker Hub.

GitHub's runners sign in to Docker Hub with an account of GitHub's, and on
2026-12-16 Docker Hub refused it for over half an hour ("429 Too Many
Requests: too many failed login attempts"). Six jobs of every pull request
failed before their first test, and nothing could merge. ``mirror.gcr.io``
holds the same images under the same digests and asks for no sign-in.

A job's services and a ``docker run`` name the mirror; a job that builds an
image sets the engine's mirror first (``.github/actions/docker-hub-mirror``),
because a Dockerfile's ``FROM`` is what people build from too.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
MIRROR_ACTION = "./.github/actions/docker-hub-mirror"
#: ``docker run`` options that take no value (the rest take the next word).
_FLAGS = frozenset({"-d", "--detach", "--rm", "-i", "-t", "-it", "--init", "--privileged", "--read-only", "-q"})


def _on_docker_hub(image: str) -> bool:
    """Whether *image* is Docker Hub's by its name: no registry host in it
    (a first part with a dot or a port), or Docker Hub's own."""
    host = image.split("/", 1)[0] if "/" in image else ""
    return not ("." in host or ":" in host or host == "localhost") or host in ("docker.io", "index.docker.io")


def _run_images(script: str) -> list[str]:
    """The image of each ``docker run`` and ``docker pull`` of *script*."""
    found = []
    for line in script.replace("\\\n", " ").splitlines():
        words = shlex.split(line, comments=True) if "docker" in line else []
        for i, word in enumerate(words[:-1]):
            if word != "docker" or words[i + 1] not in ("run", "pull"):
                continue
            rest = iter(words[i + 2:])
            for option in rest:
                if not option.startswith("-"):
                    found.append(option)
                    break
                if option not in _FLAGS and "=" not in option:
                    next(rest, None)
    return found


def straight_from_docker_hub(name: str, workflow: dict[str, Any]) -> list[str]:
    """Each place *workflow* asks Docker Hub itself for an image."""
    bad = []
    for job_name, job in (workflow.get("jobs") or {}).items():
        where = f"{name}: {job_name}"
        images = [str(s["image"]) for s in (job.get("services") or {}).values()]
        container = job.get("container")
        if container:
            images.append(str(container["image"] if isinstance(container, dict) else container))
        mirrored = False
        for step in job.get("steps") or []:
            mirrored = mirrored or step.get("uses") == MIRROR_ACTION
            script = str(step.get("run") or "")
            images += [] if mirrored else _run_images(script)
            if re.search(r"^\s*docker (?:buildx )?build\b", script, re.M) and not mirrored:
                bad.append(f"{where}: builds an image with no mirror set ({MIRROR_ACTION})")
        bad += [f"{where}: {image}" for image in images if _on_docker_hub(image) and not image.startswith("kazma")]
    return bad


def _workflows() -> dict[str, dict[str, Any]]:
    return {p.name: yaml.safe_load(p.read_text(encoding="utf-8"))
            for p in sorted((REPO / ".github" / "workflows").glob("*.yml"))}


def test_no_job_asks_docker_hub_itself() -> None:
    assert [bad for name, flow in _workflows().items() for bad in straight_from_docker_hub(name, flow)] == []


def test_the_jobs_that_need_an_image_are_seen() -> None:
    """Not vacuous: what each workflow pulls, as read here."""
    flows = _workflows()
    services = {name: [s["image"] for job in flows[name]["jobs"].values() for s in (job.get("services") or {}).values()]
                for name in ("ci.yml", "coverage.yml")}
    assert len(services["ci.yml"]) == 3 and len(services["coverage.yml"]) == 1, services
    for name in ("ci.yml", "coverage.yml"):
        scripts = [str(s.get("run") or "") for job in flows[name]["jobs"].values() for s in job.get("steps") or []]
        assert [i for s in scripts for i in _run_images(s)] == ["mirror.gcr.io/library/postgres:18"], name
        assert any("docker build" in s for s in scripts), name


def test_the_mirror_is_set_in_the_engine_before_it_is_asked() -> None:
    action = (REPO / ".github" / "actions" / "docker-hub-mirror" / "action.yml").read_text(encoding="utf-8")
    script = yaml.safe_load(action)["runs"]["steps"][0]["run"]
    assert '"registry-mirrors": ["https://mirror.gcr.io"]' in script
    assert script.index("registry-mirrors") < script.index("systemctl restart docker")


def test_control_each_way_of_asking_docker_hub_is_found() -> None:
    def job(**parts: Any) -> list[str]:
        return straight_from_docker_hub("x.yml", {"jobs": {"j": {"steps": [], **parts}}})

    digest = "@sha256:" + "a" * 64
    assert job(services={"db": {"image": "postgres:18"}}) == ["x.yml: j: postgres:18"]
    assert job(services={"db": {"image": "pgvector/pgvector:pg18" + digest}})
    assert job(services={"db": {"image": "docker.io/library/postgres:18"}})
    assert job(container="python:3.14-slim") and job(container={"image": "node:24"})
    assert job(steps=[{"run": "docker run -d --name a -e B=c \\\n  -p 1:2 postgres:18\ndocker ps"}]) == ["x.yml: j: postgres:18"]
    assert job(steps=[{"run": "docker pull -q redis:8"}]) == ["x.yml: j: redis:8"]
    build = {"run": "docker build -f Dockerfile -t kazma-x:ci ."}
    assert job(steps=[build]) and job(steps=[build, {"uses": MIRROR_ACTION}]), "the mirror comes first"
    # What is right passes.
    assert job(services={"db": {"image": "mirror.gcr.io/library/postgres:18"}}) == []
    assert job(container="ghcr.io/kazmaai/kazma:1") == [] and job(container="localhost:5000/a") == []
    assert job(steps=[{"uses": MIRROR_ACTION}, build, {"run": "docker run --rm kazma-x:ci true"}]) == []
