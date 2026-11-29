import json
import os
from pathlib import Path
import subprocess
import time

from desktop_tools import locked, niri, query


def action(name, *args):
    niri("action", name, *args)


def set_size(width, height):
    action("set-column-width", round(width))
    action("set-window-height", round(height))


def window_by_id(win_id):
    return next((window for window in query("windows") if window["id"] == win_id), None)


def restore(window, saved):
    win_id = window["id"]
    action("focus-window", "--id", win_id)
    if saved["column"] is None:
        if not window["is_floating"]:
            action("move-window-to-floating", "--id", win_id)
        set_size(*saved["size"])
        current = window_by_id(win_id)["layout"]["tile_pos_in_workspace_view"]
        if current and saved["position"]:
            dx, dy = (round(wanted - actual) for wanted, actual in zip(saved["position"], current))
            action("move-floating-window", "--id", win_id, f"--x={dx:+d}", f"--y={dy:+d}")
    else:
        action("move-window-to-tiling", "--id", win_id)
        action("move-column-to-index", saved["column"])
        action("set-column-width", round(saved["size"][0]))


def toggle():
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    compositor = Path(os.environ["NIRI_SOCKET"]).name
    state = runtime / f"dusk-kitty-dock-{compositor}.json"
    with locked("kitty-dock"):
        all_windows = query("windows")
        workspace = next((space["id"] for space in query("workspaces") if space["is_focused"]), None)
        entries = json.loads(state.read_text()) if state.exists() else {}
        entries = {key: value for key, value in entries.items()
                   if any(window["id"] == value["id"] for window in all_windows)}
        key = str(workspace)
        if key in entries:
            saved = entries[key]
            restore(window_by_id(saved["id"]), saved)
            del entries[key]
            state.write_text(json.dumps(entries))
            return
        candidates = [window for window in all_windows
                      if window["workspace_id"] == workspace
                      and (window["app_id"] or "").lower() in ("kitty", "org.kovidgoyal.kitty")]
        if not candidates:
            raise ValueError("\u5f53\u524d\u5de5\u4f5c\u533a\u6ca1\u6709 Kitty \u7a97\u53e3")
        window = next((item for item in candidates if item["is_focused"]), candidates[0])
        win_id = window["id"]
        layout = window["layout"]
        position = layout["pos_in_scrolling_layout"]
        column = position[0] if position else None
        neighbors = [item for item in all_windows if item["workspace_id"] == workspace
                     and item["id"] != win_id]
        if column and any((item["layout"]["pos_in_scrolling_layout"] or [None])[0] == column
                          for item in neighbors):
            raise ValueError("Kitty \u4e0e\u5176\u4ed6\u7a97\u53e3\u5171\u7528\u4e00\u5217\uff0c\u8bf7\u5148\u5c06\u5b83\u79fb\u5230\u72ec\u7acb\u5217")
        entries[key] = {"id": win_id, "column": column, "size": layout["tile_size"],
                        "position": layout["tile_pos_in_workspace_view"]}
        state.write_text(json.dumps(entries))
        action("focus-window", "--id", win_id)
        action("move-window-to-floating", "--id", win_id)
        output = query("focused-output")["logical"]
        width = min(760, round(output["width"] * .55))
        height = min(640, round(output["height"] * .72))
        set_size(width, height)
        # Wait for Kitty to acknowledge the resize before calculating the visible strip.
        for _ in range(12):
            current = window_by_id(win_id)
            if abs(current["layout"]["tile_size"][0] - width) < 25:
                break
            time.sleep(.03)
        actual_width = current["layout"]["tile_size"][0]
        action("move-floating-window", "--id", win_id,
               "--x", round(78 - actual_width), "--y", 76)
        parked = window_by_id(win_id)["layout"]["tile_pos_in_workspace_view"]
        if parked:
            excess = round(parked[0] + actual_width - 78)
            if excess:
                action("move-floating-window", "--id", win_id, f"--x={-excess:+d}")
        other = next((item for item in neighbors if (item["app_id"] or "").lower()
                      in ("firefox", "org.mozilla.firefox")), None)
        if other or neighbors:
            action("focus-window", "--id", (other or neighbors[0])["id"])


if __name__ == "__main__":
    try:
        toggle()
    except BlockingIOError:
        pass
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        subprocess.run(["notify-send", "Kitty", str(error)], check=False)
        raise SystemExit(1)
