"""Stops a release that holds anything of yours: check_private.py <your data\\settings.json> <zip, .exe or folder>...
Looks for your names, keys, tokens and email in every file, also inside the packed GoodMPV.exe.
Prints which kind was found, never the value."""
import json, marshal, os, re, subprocess, sys, zipfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from goodmpv import secret

if not os.path.isfile(sys.argv[1]):
    sys.exit("STOPPED: your settings weren't found, so the check for private data can't run.")
d = json.load(open(sys.argv[1], encoding="utf-8"))
vals = {}
for k in ("simklToken", "simklRefresh", "skClient", "ssKey", "simklUser", "malToken", "malRefresh", "malClient", "malUser", "spPass", "libPath"):
    v = str(d.get(k) or "")
    v = (secret.unlock(v) or "") if v.startswith("win:") else v
    if len(v) >= 4:
        vals[k] = v
vals["home folder"] = os.path.expanduser("~")
try:
    mail = subprocess.run(["git", "config", "--global", "user.email"], capture_output=True, text=True).stdout.strip()
    if mail and "noreply" not in mail:
        vals["email"] = mail
except OSError:
    pass
def pattern(v):
    """Short names only as a whole word (a name can be part of a longer word in a maths library); the rest anywhere."""
    alts = {re.escape(f.encode(e).lower()) for f in (v, v.replace("\\", "/"), v.replace("\\", "\\\\")) for e in ("utf-8", "utf-16-le")}
    p = b"(?:" + b"|".join(alts) + b")"
    return re.compile(b"(?<![a-z0-9])" + p + b"(?![a-z0-9])" if len(v) < 12 else p)


forms = {k: pattern(v) for k, v in vals.items()}


def parts(path):
    if os.path.isdir(path):
        for r, dirs, names in os.walk(path):
            dirs[:] = [x for x in dirs if x != ".git"]
            for n in names:
                p = os.path.join(r, n)
                yield os.path.relpath(p, path).replace("\\", "/"), open(p, "rb").read()
    elif path.lower().endswith(".exe"):
        from PyInstaller.archive.readers import CArchiveReader
        a = CArchiveReader(path)
        for t in a.toc:
            if t.endswith(".pyz"):
                z = a.open_embedded_archive(t)
                for m in z.toc:
                    c = z.extract(m)
                    yield "exe/" + m, marshal.dumps(c) if c is not None else b""
            else:
                yield "exe/" + t, a.extract(t) or b""
    else:
        z = zipfile.ZipFile(path)
        if z.testzip():
            sys.exit("STOPPED: the zip is damaged.")
        for n in z.namelist():
            yield n, z.read(n)


bad, n = [], 0
for path in sys.argv[2:]:
    for name, b in parts(path):
        n += 1
        low = name.lower()
        if low.startswith(("goodmpv/data/", "data/")) or re.search(r"(^|/)(settings\.json|history\.json|library\.json|simkl_\w+\.json|mal_\w+\.json|anime_match\w*\.json)|\.log$", low) and not low.startswith("exe/"):
            bad.append("file " + name)
        b = b.lower()
        bad += [f"{k} in {name}" for k, p in forms.items() if p.search(b)
                and not (k.endswith("User") and low.startswith("exe/numpy"))]      # numpy has functions with short name-like names
if bad:
    sys.exit("STOPPED, private data: " + "; ".join(bad[:10]))
print(f"Private data check: clean ({n} files, {len(vals)} values looked for)")
