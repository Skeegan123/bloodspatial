// Row-major world-to-camera rotation. Each .w is one component of the
// high part of the world-space eye. The model stride in float4s is low.w.
layout(push_constant) uniform View {
    vec4 right, down, forward, low, residual;
    vec4 metric;
    vec2 crossTerms;
    uvec2 size;
    float focal;
    uint count, shift, budget;
} view;

struct Sprite { vec4 centerAB, colorC; uvec2 bounds; float opacity; vec4 support; };
#ifdef DRAW
layout(std430,binding=2) readonly buffer Sprites { Sprite sprites[]; };
layout(std430,binding=3) readonly buffer Keys { uvec2 keys[]; };
#else
layout(std430,binding=2) buffer Sprites { Sprite sprites[]; };
layout(std430,binding=3) buffer Keys { uvec2 keys[]; };
layout(std430,binding=4) buffer Temp { uvec2 temp[]; };
layout(std430,binding=5) buffer Scratch {
    uint error, work, visible;
    uint bins[256];
    uint histogram[];
} s;

const uint block=1024;
const uint culled=0xffffffffu;
uint count() { return view.shift==0 ? view.count : s.visible; }
uint blocks() { return (count()+block-1)/block; }

uvec2 entry(uint i) {
    if (i>=count()) return uvec2(culled);
    return (view.shift&8)==0 ? keys[i] : temp[i];
}
uint digit(uint key) { return (key>>view.shift)&255; }
#endif
