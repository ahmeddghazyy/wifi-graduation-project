#!/usr/bin/env python3
"""prepare_fast.sh: demo.py's prepare step with run_quick.Quick. send.sh and stop.sh are the usual ones.   quick.py prepare [files] [--no-aes]"""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo
demo.__file__ = os.path.abspath(__file__)                          # demo.prepare() starts "this file serve" in the background

if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        import run_quick
        run_quick.Quick.FILES = [x for x in sys.argv[2:] if not x.startswith("-") and os.path.isfile(x)] or [demo.DEFAULT]
        whole = demo.picture
        def picture(r, cipher, folder, title=""):                  # one file that is no picture must not cost the pictures of the others
            from PIL import Image
            def ok(f):
                try: return demo.is_video(f["path"]) or bool(Image.open(f["path"]))
                except OSError: return False
            return whole(dict(r, files=[f for f in r["files"] if ok(f)]), cipher, folder, title)
        demo.picture = picture
        demo.serve(sys.argv[2:], run_quick.Quick)
    else:
        sys.exit(demo.prepare(sys.argv[2:]))
