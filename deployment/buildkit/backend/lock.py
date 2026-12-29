"""Derive the runtime dependency closure from the pinned Server A versions."""

import sys
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

requirements, freeze, out = (Path(a) for a in sys.argv[1:4])
EXCLUDED = {"pytest", "pytest-asyncio"}

pinned = {}
for source in (freeze, *(Path(a) for a in sys.argv[4:])):
    for line in source.read_text().splitlines():
        if line.strip():
            name, version = line.strip().split("==")
            name = canonicalize_name(name)
            if pinned.get(name, version) != version:
                raise SystemExit(f"conflicting pin for {name}")
            pinned[name] = version

todo = []
for line in requirements.read_text().splitlines():
    line = line.split("#")[0].strip()
    if line:
        req = Requirement(line)
        if canonicalize_name(req.name) not in EXCLUDED:
            todo.append(req)

seen = {}
while todo:
    req = todo.pop()
    name = canonicalize_name(req.name)
    if name not in pinned:
        raise SystemExit(f"{name} is not in the Server A freeze")
    if not req.specifier.contains(pinned[name], prereleases=True):
        raise SystemExit(f"{name}=={pinned[name]} does not satisfy {req}")
    extras = set(req.extras)
    known = seen.get(name)
    if known is not None and extras <= known:
        continue
    seen[name] = (known or set()) | extras
    dist = distribution(name)
    if dist.version != pinned[name]:
        raise SystemExit(f"build environment has {name}=={dist.version}")
    for dep in dist.requires or []:
        d = Requirement(dep)
        if d.marker is None or any(d.marker.evaluate({"extra": e}) for e in (seen[name] or {""})):
            todo.append(d)

out.write_text("".join(f"{n}=={pinned[n]}\n" for n in sorted(seen)), newline="\n")
print(f"runtime packages: {len(seen)}; excluded: {sorted(set(pinned) - set(seen))}")
