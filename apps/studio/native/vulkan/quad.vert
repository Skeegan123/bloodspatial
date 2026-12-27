#version 450
#define DRAW
#include "view.glsl"
layout(location=0) flat out vec4 centerAB;
layout(location=1) flat out vec4 colorC;
layout(location=2) flat out float opacity;
layout(location=3) flat out vec4 support;

void main() {
    Sprite sprite=sprites[keys[gl_InstanceIndex].y&0x7fffffffu];
    centerAB=sprite.centerAB;
    colorC=sprite.colorC;
    opacity=sprite.opacity;
    support=sprite.support;
    uvec2 shift=16*(uvec2(gl_VertexIndex,gl_VertexIndex>>1)&1);
    vec2 corner=vec2((sprite.bounds>>shift)&65535);
    gl_Position=vec4(2*corner/vec2(view.size)-1,0,1);
}
