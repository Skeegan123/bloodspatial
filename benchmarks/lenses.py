"""Independent lens bearings and mask sampling for X5 Mei and fitted thin-prism cameras."""

import numpy as np


class LensInversionError(ValueError):
    """One or more pixels could not be mapped back to a calibrated ray."""


def mask_pixels(image, x, y):
    """Match detector rounding for RGB masks at the feature cutoff."""
    weights = (77/256, 150/256, 29/256, 0) if image.mode == "RGB" else None
    return np.asarray(image.convert("L", weights))[y, x]


def distort(x, y, d):
    # X5 V6 coefficients put p2 before p1. Both lenses use the same polynomial
    # family on different domains (unified camera plane vs. angular radius).
    r = x*x + y*y
    a, b = d[5] + r*d[7], d[6] + r*d[8]
    k = 1 + r*(d[0] + r*(d[1] + r*(d[2] + r*(d[3] + r*d[4]))))
    return (x*k + (r + 2*x*x)*a + 2*x*y*b + r*(d[9] + r*d[11]),
            y*k + (r + 2*y*y)*b + 2*x*y*a + r*(d[10] + r*d[12]))


def bearings(camera, uv):
    """Invert lens distortion without clipping rays behind the optical equator."""
    if camera["model"] == "mei":
        fx, fy, cx, cy, xi, d = (camera[k] for k in ("fx", "fy", "cx", "cy", "xi", "d"))
        theta = np.deg2rad(camera["max_angle_deg"])
        radius = np.sin(theta) / (np.cos(theta) + xi)
    elif camera["model"] == "THIN_PRISM_FISHEYE":
        fx, fy, cx, cy, k1, k2, p1, p2, k3, k4, sx, sy = camera["params"]
        d = [k1, k2, k3, k4, 0, p2, p1, 0, 0, sx, sy, 0, 0]
        radius, xi = np.pi, None
    else:
        raise ValueError(f"Unsupported lens {camera['model']}")

    u, v = ((uv - [cx, cy]) / [fx, fy]).T
    scale = radius / np.maximum(radius, np.hypot(u, v))
    x, y = u*scale, v*scale
    # Numerical Jacobian, independent of the production derivatives.
    h = 1e-6
    for _ in range(16):
        a, b = distort(x, y, d)
        ex, ey = a-u, b-v
        if np.max(np.hypot(ex*fx, ey*fy)) < 1e-7:
            break
        ax, bx = distort(x+h, y, d)
        ay, by = distort(x, y+h, d)
        ax, bx, ay, by = ax-a, bx-b, ay-a, by-b
        det = (ax*by - ay*bx) / h
        if not np.all(det > 0):
            raise LensInversionError("Lens distortion is not locally invertible")
        x -= (by*ex - ay*ey) / det
        y -= (ax*ey - bx*ex) / det
    else:
        raise LensInversionError("Lens inversion failed to converge")
    r = np.hypot(x, y)
    if not np.all(r <= radius + 1e-9):
        raise LensInversionError("Observation lies outside the calibrated lens")
    if xi is None:
        k = np.sinc(r / np.pi)
        return np.c_[k*x, k*y, np.cos(r)]
    k = (xi + np.sqrt(1 + (1-xi*xi)*r*r)) / (1 + r*r)
    return np.c_[k*x, k*y, k-xi]


def fit_camera(sensor, width, height):
    """Fit only on the forward hemisphere, validate on an offset angular grid."""
    import pycolmap
    from scipy.optimize import least_squares

    limit = min(89.9, sensor["max_angle_deg"])

    def samples(n, m, offset):
        az, el = np.meshgrid((np.arange(m)+offset) * 2*np.pi/m,
                             (np.arange(n)+offset) * np.deg2rad(limit)/n)
        rays = np.stack([np.cos(az)*np.sin(el), np.sin(az)*np.sin(el),
                         np.cos(el)], axis=-1).reshape(-1, 3)
        x, y = (rays[:, :2] / (rays[:, 2:] + sensor["xi"])).T
        u, v = distort(x, y, sensor["d"])
        return rays, np.c_[u*sensor["fx"] + sensor["cx"], v*sensor["fy"] + sensor["cy"]]

    cam = pycolmap.Camera.create_from_model_name(
        1, "THIN_PRISM_FISHEYE", sensor["fx"]/(1 + sensor["xi"]), width, height)
    train, target = samples(60, 32, 0)

    def residual(params):
        cam.params = params
        return (cam.img_from_cam(train) - target).ravel()

    fit = least_squares(residual, cam.params, x_scale="jac")
    cam.params = fit.x
    test, reference = samples(121, 61, 0.5)
    errors = np.linalg.norm(cam.img_from_cam(test) - reference, axis=1)
    median, p95, worst = np.percentile(errors, [50, 95, 100]).tolist()
    if not fit.success or not p95 <= 0.5:
        raise ValueError(f"Fitted camera exceeds 0.5 px at p95 ({p95:.3f}) or failed to converge")
    return fit.x.tolist(), dict(limit_deg=limit, median_px=median, p95_px=p95, max_px=worst)
