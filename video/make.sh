#!/usr/bin/env bash
# Photograph the running app, then make still frames (default) or the film. Usage: bash video/make.sh [shots|stills|film]
set -euo pipefail
cd "$(dirname "$0")/.."
unset MPLBACKEND PYTHONPATH PYTHONHOME
py=.venv/bin/python
if ! $py -c 'import playwright, imageio_ffmpeg' 2>/dev/null; then
  uv pip install -q --python $py playwright imageio-ffmpeg
  $py -m playwright install --with-deps chromium
fi
case "${1:-stills}" in
  shots) $py video/capture.py ;;
  stills) $py video/render.py --stills ;;
  film) $py video/render.py ;;
esac
echo "DONE ${1:-stills}"
