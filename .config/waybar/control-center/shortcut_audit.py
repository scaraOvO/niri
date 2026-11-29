import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import appearance


def binding_key(keys):
    parts = [part.strip().casefold() for part in keys.split("+")]
    aliases = {"←": "left", "→": "right", "pgup": "page_up", "pgdn": "page_down",
               "prtsc": "print", "/": "slash", "[": "bracketleft", "]": "bracketright"}
    return (*sorted("super" if part in ("mod", "logo") else part for part in parts[:-1]),
            aliases.get(parts[-1], parts[-1]))


def audit():
    config = appearance.CONFIG / "niri/config.kdl"
    result = subprocess.run(["niri", "validate", "-c", str(config)], capture_output=True,
                            text=True, timeout=7)
    diagnostics = re.sub(r"\x1b\[[0-9;]*[mK]", "", result.stderr)
    issues = []
    bindings = {}
    for number, line in enumerate(config.read_text().splitlines(), 1):
        match = re.match(r"^\s+([\w+]+)\s*(?:[^{}]*?)\{\s*spawn(-sh)?\s+(.+);\s*\}", line)
        binding = re.match(r"^\s+((?:[\w]+\+)+[\w]+)\s*[^{}]*\{", line)
        if binding:
            key = binding_key(binding[1])
            if key in bindings:
                issues.append((key, f"第 {number} 行与第 {bindings[key]} 行重复 · {binding[1]}"))
            bindings[key] = number
        if not match:
            continue
        try:
            argv = shlex.split(match[3])
            if match[2]:
                argv = shlex.split(argv[0])
                if argv and argv[0] == "exec":
                    argv = argv[1:]
                if not argv or argv[0] in ("if", "case", "for", "while", "(", "{") or "=" in argv[0]:
                    continue
            exe = argv[0]
            if any(char in exe for char in "|;&()"):
                continue
            expanded = os.path.expandvars(os.path.expanduser(exe))
            if "/" in expanded and "$" in expanded:
                continue
            if not shutil.which(expanded):
                issues.append((binding_key(match[1]), f"第 {number} 行 · {match[1]} · 找不到 {exe}"))
            if expanded.endswith(("python", "python3")):
                script = next((arg for arg in argv[1:] if arg.endswith(".py")), "")
                script = os.path.expandvars(os.path.expanduser(script))
                if script and "$" not in script and not Path(script).is_file():
                    issues.append((binding_key(match[1]), f"第 {number} 行 · {match[1]} · 找不到脚本 {script}"))
        except (ValueError, IndexError):
            continue
    summary = "Niri 配置有效" if result.returncode == 0 else "Niri 配置验证失败"
    if result.returncode:
        issues.append((None, diagnostics.strip()))
    return summary, issues
