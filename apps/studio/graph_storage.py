"""Independent storage for long-lived descriptor matrices."""
import math
import mmap

import numpy as np


def scratch_matrix(shape, dtype=np.float32):
    """Zeroed scratch. Release large blocks when their last NumPy view goes away."""
    length = math.prod(map(int, shape))*np.dtype(dtype).itemsize
    if length < 32 << 20:
        return np.zeros(shape, dtype)
    try:
        storage = mmap.mmap(-1, length)
    except OSError:
        return np.zeros(shape, dtype)
    return np.ndarray(shape, dtype, buffer=storage)
