"""Render a connected walk and a false join between two lookalike rooms.

The route passes a 1 × 2.1 m shared print on the far wall. In the false
walk the last twelve frames are from a different room with a copy of the
print. All other surfaces have independent texture. Never pass the route
or the room labels to the solver.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

from insp import FOCALS, SIDE, render, rotation


def generate(root):
    root.mkdir(parents=True)
    rng = np.random.default_rng(517)
    rooms = []
    for _ in range(2):
        tiles = rng.random((6, 800, 800))
        rooms.append(np.clip((gaussian_filter(tiles, (0, 1.15, 1.15)) - .5)*485 + 128, 0, 255))
    rooms[1][5, 330:462, 285:562] = rooms[0][5, 330:462, 285:562]
    sensors = []
    for j, f in enumerate(FOCALS):
        sign = 1 - 2*j
        sensors.append(dict(model="mei", xi=2., fx=f, fy=f, cx=SIDE/2, cy=SIDE/2,
                            max_angle_deg=97., d=[0.]*13, r=[sign,0,0,0,1,0,0,0,sign], t=[0,0,-.016]))
    walk, other = [], []
    for i in range(24):
        x = .14*(i-11.5)
        center = np.array([x, .06*np.sin(3*x), 1.4-.3*x*x])
        for room in range(1 + (i >= 12)):
            names = [f"{i+room*24:03}-{j}.png" for j in range(2)]
            for j, name in enumerate(names):
                Image.fromarray(render(rooms[room], center, rotation(-3*x), j)).save(root/name)
            (walk if not room else other).append(dict(name=str(i), images=names))
    for name, frames in dict(full=walk, left=walk[:8], right=walk[16:],
                             repeated=walk[:12]+other, unrelated=other[4:]).items():
        spec = dict(width=SIDE, height=SIDE, sensors=sensors, frames=frames)
        (root/(name+".json")).write_text(json.dumps(spec, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    generate(parser.parse_args().out)
