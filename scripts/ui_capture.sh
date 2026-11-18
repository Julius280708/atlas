#!/bin/zsh
# UI inspection helper.
#   ui_capture.sh launch <datadir> [light|dark]   start the debug app on a data directory
#   ui_capture.sh go "<Section title>"             navigate via the Go menu
#   ui_capture.sh shot <out.png>                   capture the ATLAS window only
#   ui_capture.sh click <x> <y>                    click at window-relative point (points)
#   ui_capture.sh quit
set -euo pipefail
ROOT=${0:A:h:h}
cmd=$1; shift
win_bounds() {
  osascript -e 'tell application "System Events" to tell process "ATLAS" to get {position, size} of window 1' | tr -d ' '
}
case $cmd in
  launch)
    pkill -x ATLAS 2>/dev/null || true
    sleep 1
    mode=${2:-light}
    if [[ $mode == dark ]]; then defaults write local.atlas.dev AppleInterfaceStyle Dark; else defaults delete local.atlas.dev AppleInterfaceStyle 2>/dev/null || true; fi
    ATLAS_NO_BACKGROUND=1 ATLAS_DATA_DIR=$1 ATLAS_APPEARANCE=$mode $ROOT/app/.build/debug/ATLAS >/tmp/atlas-ui.log 2>&1 &
    for i in {1..60}; do
      if osascript -e 'tell application "System Events" to tell process "ATLAS" to count windows' 2>/dev/null | grep -q '[1-9]'; then break; fi
      sleep 0.5
    done
    osascript -e 'tell application "System Events" to set frontmost of (first process whose name is "ATLAS") to true'
    osascript -e 'tell application "System Events" to tell process "ATLAS" to set position of window 1 to {120, 80}'
    osascript -e 'tell application "System Events" to tell process "ATLAS" to set size of window 1 to {1280, 820}'
    sleep 4 ;;
  go)
    osascript -e "tell application \"System Events\" to tell process \"ATLAS\" to click menu item \"$1\" of menu \"Go\" of menu bar 1" >/dev/null
    sleep ${2:-2.5} ;;
  size)
    osascript -e "tell application \"System Events\" to tell process \"ATLAS\" to set size of window 1 to {$1, $2}"; sleep 1.5 ;;
  shot)
    b=$(win_bounds); IFS=, read x y w h <<< "$b"
    screencapture -x -R$x,$y,$w,$h "$1" ;;
  click)
    b=$(win_bounds); IFS=, read x y w h <<< "$b"
    ${0:A:h}/tools/click $((x + $1)) $((y + $2)) ${4:-single}; sleep ${3:-2} ;;
  scroll)
    b=$(win_bounds); IFS=, read x y w h <<< "$b"
    ${0:A:h}/tools/click $((x + $1)) $((y + $2)) scroll ${3:--10}; sleep 1.5 ;;
  key)
    osascript -e "tell application \"System Events\" to keystroke \"$1\"" ; sleep 1 ;;
  quit)
    pkill -x ATLAS 2>/dev/null || true ;;
esac
