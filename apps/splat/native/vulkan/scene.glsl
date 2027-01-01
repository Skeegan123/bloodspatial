// Matrices have column vectors. Model rows and camera floats match backend.blood.
// All pipelines use the same descriptors for the lifetime of a CLI session.
#extension GL_KHR_shader_subgroup_basic : require
#extension GL_KHR_shader_subgroup_arithmetic : require
#extension GL_KHR_shader_subgroup_ballot : require
#extension GL_KHR_shader_subgroup_vote : require
#extension GL_KHR_shader_subgroup_shuffle : require
#extension GL_EXT_maximal_reconvergence : require

struct Gaussian { vec4 centerLogit, scaleBase, spin, color; };
// 64-byte std430 stride. Store exclusive tile bounds without narrowing.
struct Ellipse {
    vec4 centerAB, colorC;
    float opacity, depth2;
    uint first;
    uvec4 bounds;
};
struct Reference { uint key, id; };
struct Gradient { vec4 xyA, bcOpacity, color; };
struct Moments { vec4 m[4], v[4]; };
struct Jacobian { vec4 du, dv; };
struct Tile { uint cursor, first; };

layout(std430, binding=0) buffer Model { Gaussian model[]; };
layout(std430, binding=1) buffer Projections { Ellipse ellipses[]; };
layout(std430, binding=2) buffer Bins { Tile tiles[]; };
// Only the in-place merge shares writes within a dispatch. Each later
// stage sees completed results through a command-buffer memory barrier.
#ifdef MERGE_TILES
layout(std430, binding=3) coherent buffer References { Reference refs[]; };
#else
layout(std430, binding=3) buffer References { Reference refs[]; };
#endif
// At density boundaries no derivative is live. Reuse its device-local
// storage for the edit payload, with a single transfer in each direction.
#ifdef DENSITY_EDIT
layout(std430, binding=4) buffer EditRows { uint io[]; };
#else
// Ten scalar lanes with an 8-byte alignment and a 40-byte std430 stride.
// Keep the arithmetic in vec4 registers, including the tile reduction.
struct StoredGradient { vec2 xy, aScore, bc, opacityR, gb; };
layout(std430, binding=4) buffer Gradients { StoredGradient gradients[]; };

// Ordering clears every key. The nonnegative peak can share that slot
// with the valid bit, including a zero peak when collection has ended.
void storeGradient(uint i, Gradient g) {
    refs[i].key=floatBitsToUint(g.bcOpacity.w)|0x80000000u;
    gradients[i]=StoredGradient(g.xyA.xy,g.xyA.zw,g.bcOpacity.xy,vec2(g.bcOpacity.z,g.color.x),g.color.yz);
}
Gradient loadGradient(uint i) {
    StoredGradient g=gradients[i];
    float peak=uintBitsToFloat(refs[i].key&0x7fffffffu);
    return Gradient(vec4(g.xy,g.aScore),vec4(g.bc,g.opacityR.x,peak),vec4(g.opacityR.y,g.gb,0));
}
#endif
layout(std430, binding=5) buffer History { Moments moments[]; };
layout(std430, binding=7) readonly buffer Targets { uint target[]; };
layout(std430, binding=8) writeonly buffer Render { float rgb[]; };
layout(std430, binding=9) buffer Counts {
    uint total, updated, error, invalidStep;
    // Three tightly packed VkDispatchIndirectCommand records. A failed
    // projection leaves all three zero from the initial buffer clear.
    uint work[9];
} stats;
layout(std430, binding=10) readonly buffer Frame {
    uint w, h, n, capacity;
    float rate;
    uint bits, denominator, robust;
    uint collect, geometry, surface, op;
    float camera[31];
    uint count, limitStretch, bands;
    float lens[3];
    uint iteration, skip;
    float movement, pressure, variance, colorRate, opacityRate, widthRate, turnRate;
    vec2 offsets[81];
    uint registration;
    float localColor, filterStrength;
} s;
layout(std430, binding=11) buffer Derivatives { Jacobian jacobians[]; };
layout(std430, binding=12) buffer Scores { vec4 evidence[]; };
layout(std430, binding=13) readonly buffer Planes { vec4 patches[]; };
#ifdef UPDATE_MODEL
layout(std430, binding=14) buffer BandMoments { vec2 history[]; };
#else
layout(std430, binding=14) readonly buffer Bounds { uint ranges[]; };
#endif

// Project, scatter, optimize and all density edits use 128 lanes per
// group. The caller pads only the last row of the two-dimensional grid.
uint rowId() { return gl_GlobalInvocationID.x+gl_GlobalInvocationID.y*gl_NumWorkGroups.x*128u; }

uint columns() { return (s.w+7)/8; }
uint tileCount() { return columns()*((s.h+7)/8); }
// Larger rows are reduced by a full subgroup before the Adam dispatch.
const uint serialGradientLimit=16u;

uint area(uvec4 b) { return (b.z-b.x)*(b.w-b.y); }
uint slot(Ellipse e, uvec2 tile) {
    uvec4 b=e.bounds;
    return e.first+(tile.y-b.y)*(b.z-b.x)+tile.x-b.x;
}

bool finite(float x) { return (floatBitsToUint(x)&0x7f800000u)!=0x7f800000u; }
bool finite4(vec4 x) {
    return all(notEqual(floatBitsToUint(x)&0x7f800000u,uvec4(0x7f800000u)));
}

mat3 orientation(Gaussian g) {
    vec3 v=g.spin.xyz;
    float a=2*g.spin.w*g.spin.w-1;
    mat3 m;
    for (uint i=0;i<3;i++) {
        vec3 e=vec3(0);
        e[i]=1;
        m[i]=a*e+2*v[i]*v+2*g.spin.w*cross(v,e);
    }
    return m;
}

mat3 axes(Gaussian g) {
    vec3 widths=exp(g.scaleBase.xyz);
    mat3 m=orientation(g);
    return mat3(widths.x*m[0],widths.y*m[1],widths.z*m[2]);
}
