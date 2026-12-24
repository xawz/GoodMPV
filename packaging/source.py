"""Copies the source that goes on GitHub: source.py <folder>. Only what is listed here is copied."""
import os, shutil, sys
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = os.path.abspath(sys.argv[1])
TYPES = (".py", ".qml", ".json", ".svg", ".png", ".ico", ".txt", ".spec", ".md", ".glsl")
for n in ("goodmpv", "qml", "packaging", "shaders"):
    shutil.rmtree(os.path.join(out, n), ignore_errors=True)
    for d, dirs, names in os.walk(os.path.join(here, n)):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", "repo", "data")]
        for f in names:
            if f.endswith(TYPES):
                dst = os.path.join(out, os.path.relpath(os.path.join(d, f), here))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(os.path.join(d, f), dst)
for f in ("main.py", "build.ps1"):
    shutil.copyfile(os.path.join(here, f), os.path.join(out, f))
for f in os.listdir(os.path.join(here, "packaging", "repo")):
    shutil.copyfile(os.path.join(here, "packaging", "repo", f), os.path.join(out, f))
