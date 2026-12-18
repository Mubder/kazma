"""A council of models: several models discuss one subject in rounds, and
the person joins as the tenth seat ("Me"). Stage 1: no web, no sources, no
tools; the models speak from what they already know.

``store`` is the only writer to ``council.db``; ``steps`` and ``points`` are
pure; ``engine`` drives; ``seat`` makes one bound call; ``prompts`` builds
every model input, fenced; ``spend`` holds the money; ``view`` and
``choice`` serve the page. See ``docs/docs/guide/council.md``.
"""
