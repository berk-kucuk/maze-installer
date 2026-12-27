#!/usr/bin/env bash
# Draw the installer artwork (gen.py) and put the PNGs into the branding folder.
# Needs: librsvg (rsvg-convert), ImageMagick, the Inter font.
set -euo pipefail
here="$(dirname "$(readlink -f "$0")")"
brand="${1:-${here}/../../maze-installer/usr/share/calamares/branding/maze}"
python3 "${here}/gen.py" "${brand}" en
python3 "${here}/gen.py" "${brand}" tr
render() {      # the design has no colour: greyscale keeps the files small
    local svg="$1" out="${brand}/$(basename "${1%.svg}").png" type=0
    [[ "$(basename "${svg}")" == *-bg.svg ]] || type=4      # 4 = grey + alpha
    rsvg-convert ${2:+-w "$2"} "${svg}" -o "${svg%.svg}.tmp.png"
    magick "${svg%.svg}.tmp.png" -colorspace Gray -define png:color-type="${type}" "${out}"
    rm -f "${svg%.svg}.tmp.png" "${svg}"
}
for svg in "${here}"/slide-*.svg; do render "${svg}" & done
wait
render "${here}/welcome.svg" 760
echo "written to ${brand}"
