#!/usr/bin/env python3
"""Run commands on the screen: opens a terminal, types each command with the real keyboard, waits for its end.
  show_cmd.py [--shot file.png] [--timeout s] "command 1" "command 2" ...      stops at the first command that fails"""
import sys
import show_demo as S


def main():
    args, shot, limit = sys.argv[1:], None, 600
    while args and args[0] in ("--shot", "--timeout"):
        k, v = args.pop(0), args.pop(0)
        shot, limit = (v, limit) if k == "--shot" else (shot, float(v))
    if S.d.locked():
        sys.exit("the screen is locked")
    english = S.d.english()
    try:
        w = S.terminal("1 COMMANDS", (200, 80, 1700, 1250), 1.15, "clear"); S.time.sleep(1); S.d.click(w, 0.5, 0.6); rc = 0
        for c in args:
            rc = S.run(w, c, limit)
            if shot: S.d.focus(w); S.d.picture(w, shot)
            if rc: break
        sys.exit(rc)
    finally:
        S.d.language(english)


if __name__ == "__main__":
    main()
