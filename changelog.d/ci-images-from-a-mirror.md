## Kazma's checks no longer depend on Docker Hub (2026-12-17)

**Developer** · GitHub's checks take their Docker images from Google's public mirror of Docker Hub.

Docker Hub refused GitHub's machines for over half an hour, and no pull request could merge. The images are the same ones, under the same digests. Nothing changes for an install.
