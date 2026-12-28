#version 450
#include "../support.h"
BST_SUPPORT(vec3,vec4)
layout(location=0) flat in vec4 centerAB;
layout(location=1) flat in vec4 colorC;
layout(location=2) flat in float opacity;
layout(location=3) flat in vec4 support;
layout(location=0) out vec4 color;

void main() {
    vec2 d=gl_FragCoord.xy-centerAB.xy;
    float a=centerAB.z, b=centerAB.w, c=colorC.w;
    float residual=d.y-b*d.x;
    float q=a<0 ? -a*d.x*d.x+c*residual*residual :
                  dot(vec2(a*d.x+b*d.y,b*d.x+c*d.y),d);
    if (q>9) discard;
    q=rayDistance(q,d.x,d.y,support);
    if (q>9) discard;
    float alpha=opacity*exp(-0.5*q);
    color=vec4(colorC.rgb*alpha,alpha);
}
