"""Local metric scale and vertical observations for a visual section graph."""
import numpy as np
from scipy.spatial.transform import Rotation


def _second(x, times):
    velocity = np.diff(x, axis=0)/np.diff(times)[:, None]
    return 2*np.diff(velocity, axis=0)/(times[2:]-times[:-2])[:, None]


def _estimate(center, rig, times, force, lever):
    # A constant change of velocity is indistinguishable from gravity.
    # Only variation of acceleration constrains the local metric scale.
    x = _second(center, times)
    y = np.einsum("nji,nj->ni", rig[1:-1], force) - _second(rig.transpose(0,2,1) @ lever, times)
    w = np.ones(len(x))
    for _ in range(6):
        a = x - np.average(x, axis=0, weights=w)
        b = y - np.average(y, axis=0, weights=w)
        energy = np.sum(w[:, None]*a*a)
        if energy < 1e-8:
            return None
        scale = np.sum(w[:, None]*a*b)/energy
        gravity = np.average(y-x*scale, axis=0, weights=w)
        errors = np.linalg.norm(b-a*scale, axis=1)
        w = 1/(1+(errors/.22)**2)
    motion = np.sqrt(np.sum(w[:, None]*b*b)/w.sum())
    noise = np.median(errors)
    g = np.linalg.norm(gravity)
    if (not 0 < scale < 100 or not 9.4 < g < 10.2 or motion < .17 or
            noise > min(.35, .38*motion) or w.sum() < .45*len(x)):
        return None
    # Neighboring triangular averages share half an interval. Retain a
    # systematic error floor even with many measured accelerations.
    sigma = float(np.clip(noise/(motion*np.sqrt(w.sum()/2)), .012, .085))
    return dict(scale=float(scale), gravity=(gravity/g).tolist(), sigma=sigma, samples=len(x),
                excitation=float(motion), median_error=float(noise))


def observe(sections, motion, evidence):
    """Measure scale independently in local section coordinates, before graph fitting."""
    keys = np.asarray(motion["keyframes"], int)
    times = np.asarray(motion["times"])
    gyro = np.asarray(motion["rotations"])
    force = np.asarray(motion["key_forces"])
    lever = np.asarray(motion["lever"])
    observations = []
    for i, (start, views) in enumerate(sections):
        a, b = keys.searchsorted([start, start+len(views)])
        if b-a < 24:
            continue
        ids = keys[a:b]
        rows = [views[k-start] for k in ids]
        r = np.array([v["r"] for v in rows]).reshape(-1,3,3)
        centers = -np.einsum("nji,nj->ni", r, [v["t"] for v in rows])
        # Compare short increments only. Integrated heading can drift.
        disagreement = r.transpose(0,2,1) @ gyro[ids]
        error = Rotation.from_matrix(disagreement[1:] @ disagreement[:-1].transpose(0,2,1)).magnitude()
        p95 = np.rad2deg(np.percentile(error,95))
        if p95 > 1.5:
            continue
        obs = _estimate(centers, r, times[ids], force[a:b-2], lever)
        if obs:
            observations.append(dict(section=i, gyro_p95_deg=float(p95), **obs))
    evidence.update(observations=observations, sections=len(sections))
    if len(observations) < max(2, len(sections)//2):
        evidence.update(reason="Insufficient excited sections with consistent gyro measurements")
        return []
    return observations


class Priors:
    """Joint log metric scale and vertical in the visual gauge."""
    def __init__(self, observations, initial):
        self.index = np.array([o["section"] for o in observations])
        self.log = np.log([o["scale"] for o in observations])
        self.std = np.array([o["sigma"] for o in observations])
        self.g = np.array([o["gravity"] for o in observations])
        self.origin = np.median(self.log-np.log([initial[i].scale for i in self.index]))
        self.vertical = np.median([initial[i].q @ g for i,g in zip(self.index,self.g)],axis=0)

    def residual(self, params, rotation, scales):
        scale = np.log(scales[self.index])+self.origin+params[0]-self.log
        gravity = np.einsum("nij,nj->ni",rotation[self.index],self.g)-self.vertical-params[1:]
        return np.column_stack((scale/self.std, gravity/np.deg2rad(.22))).ravel()


def seeds(sections, poses):
    """Refit only the initial guesses for native point triangulation after BA."""
    from section_graph import _cameras, _Similarity
    transforms = []
    for start,views in sections:
        x,r = _cameras(views)
        adjusted = [dict(v,**poses[i]) for i,v in enumerate(views,start)]
        y,s = _cameras(adjusted)
        q = Rotation.from_matrix(s.transpose(0,2,1) @ r).mean().as_matrix()
        a = np.mean(x,axis=0)
        b = np.mean(y,axis=0)
        scale = np.sum(((x-a)@q.T)*(y-b))/np.sum((x-a)**2)
        if not 0 < scale < 100:
            raise ValueError("Degenerate adjusted section")
        transforms.append(_Similarity(q,b-scale*(q@a),scale).record())
    return transforms
