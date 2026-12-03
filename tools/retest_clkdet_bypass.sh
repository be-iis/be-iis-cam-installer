#!/usr/bin/env bash
# Compare the MAX96717 PCLK detector bypass on the initialized imx708-revb Link A.
set -eu

if [[ $# -gt 1 || ($# -eq 1 && $1 != --preview-1fps) ]]; then
    echo "Usage: bash $0 [--preview-1fps]" >&2
    exit 2
fi

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
check_link_a() {
    local links
    links=$(sudo i2ctransfer -y 11 w2@0x28 0x0f 0x00 r1) || return 1
    if (( (links & 3) != 1 )); then
        echo "Expected Link A only. Link select is $links. Stop capture and run make pipeline-a PROFILE=imx708-revb." >&2
        return 1
    fi
}

read_video_tx0() {
    sudo i2ctransfer -y 11 w2@0x40 0x01 0x10 r1
}

set_bypass() {
    local mask=$1 current updated actual
    check_link_a || return 1
    current=$(read_video_tx0) || return 1
    updated=$(( (current & ~4) | mask ))
    if (( current != updated )); then
        sudo i2ctransfer -y 11 w3@0x40 0x01 0x10 "$updated" || return 1
    fi
    actual=$(read_video_tx0) || return 1
    if (( (actual & 4) != mask )); then
        echo "VIDEO_TX0=$actual: CLKDET_BYP readback mismatch." >&2
        return 1
    fi
    printf 'VIDEO_TX0=%s CLKDET_BYP=%d\n' "$actual" "$((mask >> 2))"
}

check_link_a
camera=$(/usr/bin/python3 - <<'PY'
from picamera2 import Picamera2

indices = [i for i, info in enumerate(Picamera2.global_camera_info())
           if info["Id"].endswith("/imx708@52")]
if len(indices) != 1:
    raise SystemExit("Expected exactly one IMX708 at Link A alias 0x52.")
print(indices[0])
PY
)
original=$(read_video_tx0)
original_mask=$((original & 4))
preview_config=''
restore_bypass() {
    if [[ -n $preview_config ]]; then
        rm -f -- "$preview_config"
    fi
    echo "Restoring original CLKDET_BYP setting."
    set_bypass "$original_mask" || { echo "Restoration could not be verified." >&2; exit 1; }
}
trap restore_bypass EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ${1:-} == --preview-1fps ]]; then
    set_bypass 4
    if [[ -z ${LIBCAMERA_RPI_CONFIG_FILE:-} ]]; then
        # A one-second frame period coincides with the Pi's default minimum timeout.
        preview_config=$(mktemp)
        printf '%s\n' '{"version":1.0,"target":"pisp","pipeline_handler":{"camera_timeout_value_ms":5000}}' > "$preview_config"
        export LIBCAMERA_RPI_CONFIG_FILE="$preview_config"
    fi
    printf 'Link A, camera %s: live preview at 9.4 fps, then 1 fps.\n' "$camera"
    timeout -k 5s 55s /usr/bin/python3 -u "$script_dir/test_low_framerate.py" --camera "$camera" --fps 1 --preview
    exit 0
fi

for mask in 0 4 0; do
    printf '\n=== Link A, camera %s, CLKDET_BYP=%d ===\n' "$camera" "$((mask >> 2))"
    set_bypass "$mask"
    timeout -k 5s 35s /usr/bin/python3 -u "$script_dir/test_low_framerate.py" --camera "$camera" --fps 5
done
