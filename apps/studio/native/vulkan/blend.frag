#version 450
#include "energy.glsl"
#include "../support.h"
BST_SUPPORT(vec3,vec4)
layout(location=0) flat in vec4 centerAB;
layout(location=1) flat in vec4 colorC;
layout(location=2) flat in float opacity;
layout(location=3) flat in vec4 support;
layout(location=0) out vec4 color;

void main() {
    vec2 d=gl_FragCoord.xy-centerAB.xy;
    float q=energy(d,centerAB.zw,colorC.w);
    if (q>9) discard;
    q=rayDistance(q,d.x,d.y,support);
    if (q>9) discard;
    float alpha=opacity*exp(-0.5*q);
    color=vec4(colorC.rgb*alpha,alpha);
}
