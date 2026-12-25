"use strict";

// Fit a single positive similarity from reference to current using common
// rig centers. An independent SVD implementation lives in evaluate/repair.py.
function compareCameraPaths(current, reference) {
    if (current.length !== reference.length || current.some((v,i) => v.name !== reference[i].name)) return null;
    const dot = (a,b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
    const subtract = (a,b) => a.map((x,k) => x-b[k]);
    const center = ({r,t}) => [0,1,2].map(j => -t[0]*r[j]-t[1]*r[j+3]-t[2]*r[j+6]);
    const common = current.flatMap((v,i) => v.registered && reference[i].registered ? [i] : []);
    if (common.length < 3) return null;
    const a = common.map(i => center(reference[i]));
    const b = common.map(i => center(current[i]));
    const mean = rows => [0,1,2].map(k => rows.reduce((s,p) => s+p[k],0) / rows.length);
    const origin = mean(a), target = mean(b);
    const x = a.map(p => subtract(p,origin)), y = b.map(p => subtract(p,target));
    let span = 0;
    for (let i = 1; i < y.length; i++) {
        for (let j = 0; j < i; j++) {
            const d = subtract(y[i],y[j]);
            span = Math.max(span,dot(d,d));
        }
    }
    const energy = x.reduce((s,p) => s+dot(p,p),0);
    if (!(span > 0 && energy > 0)) return null;
    let rotate = pathRotation(x,y);
    if (!rotate) {
        // A straight line is ambiguous about its own axis. The rows of
        // a world-to-rig rotation are that camera's axes in world space.
        const axes = views => common.flatMap(i => [0,3,6].map(k => views[i].r.slice(k,k+3)));
        rotate = pathRotation(axes(reference),axes(current));
        if (!rotate) return null;
    }
    const rotated = x.map(rotate);
    const scale = rotated.reduce((s,p,i) => s+dot(p,y[i]),0)/energy;
    if (!(scale > 0 && Number.isFinite(scale))) return null;
    const frames = Array(current.length).fill(null);
    let total = 0, peak = common[0];
    for (const [j,i] of common.entries()) {
        const p = rotated[j].map((v,k) => v*scale+target[k]);
        const d = subtract(p,b[j]);
        const fraction = Math.sqrt(dot(d,d)/span);
        let squared = 0;
        for (const k of [0,3,6]) {
            const offset = subtract(rotate(reference[i].r.slice(k,k+3)),current[i].r.slice(k,k+3));
            squared += dot(offset,offset);
        }
        const angle = 360/Math.PI*Math.asin(Math.min(1,Math.sqrt(squared/8)));
        if (!Number.isFinite(angle+fraction)) return null;
        frames[i] = {p,fraction,angle};
        if (fraction > frames[peak].fraction) peak = i;
        total += fraction*fraction;
    }
    return {frames, peak, count:common.length, rms:Math.sqrt(total/common.length)};
}

// Horn's absolute orientation. The largest eigenvector of this symmetric
// matrix is a unit quaternion, so a reflection is never a candidate.
function pathRotation(x,y) {
    const [a,b,c,d,e,f,g,h,i] = Array.from({length:9},(_,k) =>
        x.reduce((s,p,j) => s+p[Math.floor(k/3)]*y[j][k%3],0));
    const m = [[a+e+i, f-h, g-c, b-d], [f-h, a-e-i, b+d, c+g],
               [g-c, b+d, e-a-i, f+h], [b-d, c+g, f+h, i-a-e]];
    const axes = [0,1,2,3];
    const q = axes.map(j => axes.map(k => Number(j === k)));
    const norm = Math.max(...m.flat().map(Math.abs));
    if (!(norm > 0 && Number.isFinite(norm))) return null;
    for (let sweep = 0; sweep < 20; sweep++) {
        let done = true;
        for (const j of axes) for (let k = j+1; k < 4; k++) {
            if (Math.abs(m[j][k]) <= norm*1e-14) continue;
            done = false;
            const angle = .5*Math.atan2(2*m[j][k],m[k][k]-m[j][j]);
            const cs = Math.cos(angle), sn = Math.sin(angle);
            const turn = row => {
                const p = row[j], r = row[k];
                row[j] = cs*p-sn*r;
                row[k] = sn*p+cs*r;
            };
            m.forEach(turn);
            q.forEach(turn);
            for (const t of axes) {
                const p = m[j][t], r = m[k][t];
                m[j][t] = cs*p-sn*r;
                m[k][t] = sn*p+cs*r;
            }
        }
        if (done) break;
    }
    const [top,next] = axes.sort((j,k) => m[k][k]-m[j][j]);
    if (m[top][top]-m[next][next] <= norm*1e-10) return null;
    const [w,u,v,z] = q.map(row => row[top]);
    return ([p,r,s]) => {
        const l = 2*(v*s-z*r), t = 2*(z*p-u*s), n = 2*(u*r-v*p);
        return [p+w*l+v*n-z*t, r+w*t+z*l-u*n, s+w*n+u*t-v*l];
    };
}
