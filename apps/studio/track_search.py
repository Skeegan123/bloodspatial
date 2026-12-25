"""Propose correspondences between local landmarks. Only geometry can verify them."""
from concurrent.futures import ThreadPoolExecutor
from threading import local
from time import perf_counter

import numpy as np
from scipy.sparse import coo_matrix
from scipy.spatial import cKDTree

from graph_storage import scratch_matrix
from project import require


def _words(features, threads):
    """Learn a spherical vocabulary from this capture. Probe two cells per query."""
    count = min(4096, max(2, len(features)//256))
    rng = np.random.default_rng(871)
    sample = features[rng.choice(len(features), min(len(features), count*16), replace=False)]
    words = sample[:count].copy()

    def assign(rows, second):
        labels = np.empty((len(rows), 2), np.int16) if second else np.empty(len(rows), np.intp)

        def chunk(batch):
            scores = scratch.scores[:len(rows[batch])]
            np.matmul(rows[batch], words.T, out=scores)
            best = scores.argmax(axis=1)
            if second:
                scores[np.arange(len(best)), best] = -1
                labels[batch, 0] = best
                labels[batch, 1] = scores.argmax(axis=1)
            else:
                labels[batch] = best

        batches = (slice(i, i+2048) for i in range(0, len(rows), 2048))
        # Join before updating the shared vocabulary in sample order.
        list(pool.map(chunk, batches))
        return labels

    # Up to four 32 MiB score buffers. Each batch owns its label rows.
    scratch = local()

    def initialize():
        scratch.scores = np.empty((min(2048, len(features)), count), np.float32)

    with ThreadPoolExecutor(max_workers=min(threads, 4), initializer=initialize) as pool:
        for _ in range(3):
            labels = assign(sample, False)
            totals = np.zeros_like(words)
            np.add.at(totals, labels, sample)
            norm = np.linalg.norm(totals, axis=1)
            used = norm > 0
            words[used] = totals[used]/norm[used, None]
        return assign(features, True)


def _exclude_local(scores, source, gallery):
    """Mask votes within three blocks, given gallery block IDs in sorted order."""
    lo, hi = np.searchsorted(gallery, (source-3, source+4))
    counts = hi-lo
    rows = np.repeat(np.arange(len(source)), counts)
    # In the flattened list of local matches each row ends at counts.cumsum().
    # Shift its indices to end at the exclusive gallery bound instead.
    cols = np.arange(len(rows)) + (hi-counts.cumsum())[rows]
    scores[rows, cols] = -1


def _votes(features, block, sizes, threads):
    """One vote per track for its most distinctive nonlocal match, in either direction."""
    words = _words(features, threads)
    queries = np.argsort(words.ravel(), kind="stable")
    stops = np.r_[0, np.cumsum(np.bincount(words.ravel()))]
    winner = np.zeros(words.size, dtype=np.intp)
    best = np.full(words.size, -1, dtype=np.float32)
    second = best.copy()
    for first, stop in zip(stops[:-1], stops[1:]):
        # Even query IDs are the primary postings, already in stable track order.
        probes = queries[first:stop]
        members = probes[(probes & 1) == 0]//2
        if not len(members):
            continue
        # Sample frequent words along the whole walk. This bounds comparisons
        # even if most of a long corridor has the same repeated texture.
        if len(members) > 512:
            members = members[np.linspace(0, len(members)-1, 512, dtype=int)]
        target = features[members].T
        gallery = block[members]
        for start in range(first, stop, 1024):
            rows = queries[start:min(start+1024, stop)]
            src = rows//2
            scores = features[src] @ target
            _exclude_local(scores, block[src], gallery)
            j = scores.argmax(axis=1)
            winner[rows] = members[j]
            chosen = np.arange(len(rows)), j
            best[rows] = scores[chosen]
            scores[chosen] = -1
            second[rows] = scores.max(axis=1)

    # Each gallery track belongs to exactly one cell. A close runner-up
    # in either probe reduces the vote, including repeated exact copies.
    i = 2*np.arange(len(features))+(best[1::2] > best[::2])
    other = np.maximum(second[i], best[i ^ 1])
    use = (other >= 0) & (best[i] > other) & (other < 1-1e-6)
    source, target = block[use], block[winner[i[use]]]
    margin = (np.minimum(1, best[i[use]])-other[use])/(1-other[use])
    score = margin**2/np.sqrt(sizes[source]*sizes[target])
    return coo_matrix((score, (source, target)), shape=(len(sizes),)*2).tocsr()


def _schedule(features, block, sizes, centers, evidence, threads):
    """Keep ordered neighbors, then expand the strongest visual votes along both visits."""
    n = len(sizes)
    pairs = {(i, j) for i in range(n) for j in range(i+1, min(i+4, n))}
    evidence["sequence_pairs"] = len(pairs)
    if n <= 24:
        pairs.update((i, j) for i in range(n) for j in range(i+4, n))
    else:
        votes = _votes(features, block, sizes, threads)
        for i in range(n):
            row = slice(votes.indptr[i], votes.indptr[i+1])
            ranked = votes.indices[row][np.argsort(-votes.data[row], kind="stable")]
            # One block may see a corner briefly, the other for most of its
            # duration. Requiring a mutual shortlist loses asymmetric returns.
            expanded = []
            for j in ranked[:16]:
                j = int(j)
                pairs.add(tuple(sorted((i, j))))
                if len(expanded) < 3 and all(abs(j-k) > 1 for k in expanded):
                    expanded.append(j)
                    for k in (j-1, j+1):
                        if 0 <= k < n:
                            pairs.add(tuple(sorted((i, k))))
    evidence["visual_pairs_added"] = len(pairs)-evidence["sequence_pairs"]
    if centers is not None:
        # Position estimates add work only. They never veto a visual link.
        _, neighbors = cKDTree(centers).query(centers, k=min(96, n))
        for i, row in enumerate(neighbors):
            # Avoid spending the whole spatial budget on the consecutive
            # images of one pass, even when the operator pauses or turns.
            added = distant = 0
            for j in row:
                if abs(j-i) <= 3:
                    continue
                far = abs(j-i) > 24
                if added < 16 or (far and distant < 12):
                    pairs.add(tuple(sorted((i, int(j)))))
                    added += 1
                    distant += int(far)
    evidence["block_pairs"] = len(pairs)
    return sorted(pairs)


def _match(left, right, scratch):
    """Reciprocal nearest neighbors with a distinct runner-up on both sides."""
    # Reshape a flat prefix so each block pair still gets a contiguous matrix.
    scores = scratch[:len(left)*len(right)].reshape(len(left), len(right))
    np.matmul(left, right.T, out=scores)
    # Checking column maxima in place avoids materializing a transposed
    # matrix for argmax. Reject joint winners before removing the best.
    fwd = scores.argmax(axis=1)
    best = scores[np.arange(len(fwd)), fwd]
    a = np.flatnonzero(best == scores.max(axis=0)[fwd])
    claims = np.bincount(fwd[a], minlength=len(right))
    a = a[claims[fwd[a]] == 1]
    b = fwd[a]
    best = np.minimum(1, best[a])
    # The reciprocal set touches each row and column at most once. Removing
    # those entries exposes both second choices without a full matrix sort.
    scores[a, b] = -1
    x, y = scores.max(axis=1)[a], scores.max(axis=0)[b]
    # Unit vectors have squared distance 2(1-cosine). Favor agreement but
    # allow a clearer match on one visit to help a cluttered second visit.
    u = (best-x)/np.maximum(1-x, 1e-6)
    v = (best-y)/np.maximum(1-y, 1e-6)
    quality = .6*np.minimum(u, v)+.4*np.maximum(u, v)
    keep = (quality >= .18) & (best > np.maximum(x, y)+1e-6) & (np.minimum(x, y) >= 0)
    return a[keep], b[keep], quality[keep]


class Blocks:
    """A shared exposure order for upright and oriented local-track searches.

    Both lenses share a block so reversed visits can exchange sensors.
    Provide one median exposure index per track and optional centers per exposure.
    """
    def __init__(self, slots, times, centers=None):
        slots = np.asarray(slots)
        require(slots.ndim == 1 and np.issubdtype(slots.dtype, np.integer) and
                np.all((0 <= slots) & (slots < len(times))), "Invalid track search input")
        self.order = np.argsort(slots, kind="stable")
        self.frames = slots[self.order]
        # Up to four exposures per block. Also cap the size of a dot product on busy frames.
        boundaries = np.r_[0, np.flatnonzero(np.diff(self.frames//4))+1, len(slots)]
        starts = []
        for i, j in zip(boundaries[:-1], boundaries[1:]):
            chunks = (j-i+1535)//1536
            starts.extend(i+k*(j-i)//chunks for k in range(chunks))
        self.starts = np.asarray(starts, dtype=int)
        self.sizes = np.diff(np.r_[self.starts, len(slots)])
        self.block = np.repeat(np.arange(len(starts), dtype=np.int32), self.sizes)
        self.centers = None
        if centers is not None:
            self.centers = np.asarray(centers)[self.frames[self.starts+self.sizes//2]]

    def candidates(self, descriptors, evidence, threads=1, *, attempted=None, orient=None):
        """Return earlier track IDs, later track IDs and descriptor confidences.

        Supply one unit descriptor per track. An optional orientation callback
        receives the destination row of each track and returns descriptors in
        that order, avoiding a full second copy of the rotated features.
        """
        start = perf_counter()
        order, frames = self.order, self.frames
        starts, sizes = self.starts, self.sizes
        require(descriptors.shape == (len(order), 128), "Invalid track search input")
        evidence.update(tracks=len(order), blocks=len(starts))
        if len(starts) < 2:
            return order[:0], order[:0], np.empty(0, np.float32)
        if orient is None:
            features = scratch_matrix(descriptors.shape, descriptors.dtype)
            np.take(descriptors, order, axis=0, out=features, mode="clip")
            features = np.asarray(features, dtype=np.float32)
        else:
            inverse = np.empty_like(order)
            inverse[order] = np.arange(len(order))
            features = orient(inverse)
            del inverse
            require(features.shape == descriptors.shape and features.dtype == np.float32,
                    "Invalid oriented descriptors")
        pairs = _schedule(features, self.block, sizes, self.centers, evidence, threads)
        if attempted is not None:
            starts4 = (frames[starts]//4)*4
            attempted.update((int(starts4[i]), int(starts4[j])) for i, j in pairs if starts4[i] != starts4[j])
        split = perf_counter()

        worker = local()

        def initialize():
            worker.scratch = np.empty(sizes.max()**2, np.float32)

        def match(pair):
            i, j = pair
            # A busy four-position block can span several matrix chunks.
            # Skip only when no row could possibly survive the gap check.
            if frames[starts[j]+sizes[j]-1]-frames[starts[i]] < 4:
                return order[:0], order[:0], np.empty(0, np.float32)
            left = features[starts[i]:starts[i]+sizes[i]]
            right = features[starts[j]:starts[j]+sizes[j]]
            a, b, q = _match(left, right, worker.scratch)
            a, b = a+starts[i], b+starts[j]
            keep = np.flatnonzero(frames[b]-frames[a] >= 4)
            if len(keep) > 256:
                keep = keep[np.argsort(-q[keep], kind="stable")[:256]]
            return order[a[keep]], order[b[keep]], q[keep]

        with ThreadPoolExecutor(max_workers=min(threads, 8), initializer=initialize) as pool:
            a, b, q = (np.concatenate(rows) for rows in zip(*pool.map(match, pairs)))
        evidence.update(links=len(q), retrieval_seconds=round(split-start, 4),
                        matching_seconds=round(perf_counter()-split, 4))
        return a, b, q
