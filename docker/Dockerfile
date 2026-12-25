# Default image for Module Runner tasks and publication checks: Python and nothing else.
# Build with `python tools/build_image.py`; it uses the local base image and needs no network
# once python:3.14-slim has been pulled.
FROM python:3.14-slim
# Task containers run as 1000:1000; give that ID a name and a group.
RUN useradd --uid 1000 --user-group --no-create-home --home-dir /home/agent agent
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 1000:1000
