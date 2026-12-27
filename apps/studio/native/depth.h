// A small translation can move two neighboring colors onto the same
// rounded depth. Recover the rounding errors in the eye subtraction,
// squares and sum before encoding the reference squared distance in f32.
// Keep these operations ordered even when the adapter enables optimizations.
// The result includes the signed residual and a tolerance for arithmetic,
// split coordinates and pose rounding. Mark rows near rounding midpoints
// in the high bit of their model index for a post-sort overlap check.
#define BST_DEPTH_KEY(V,Q) \
V depthKey(V position,V eye,V low,V eyeLow,V offset,float skew,float adjustment) { \
    Q V diff=position-eye; \
    Q V b=diff-position; \
    Q V lo=((position-(diff-b))-(eye+b))+(low-eyeLow); \
    Q V ray=diff+lo; \
    Q V tail=lo-(ray-diff); \
    Q V square=ray*ray; \
    Q V split=4097.0f*ray; \
    Q V coarse=split-(split-ray); \
    Q V fine=ray-coarse; \
    Q V correction=((coarse*coarse-square)+2.0f*coarse*fine)+fine*fine+2.0f*ray*tail; \
    Q float xy=square.x+square.y; \
    Q float y=xy-square.x; \
    Q float exy=(square.x-(xy-y))+(square.y-y); \
    Q float sum=xy+square.z; \
    Q float z=sum-xy; \
    Q float ez=(xy-(sum-z))+(square.z-z); \
    Q float step=((exy+ez)+((correction.x+correction.y)+correction.z))+adjustment; \
    Q float key=sum+step; \
    Q float error=(sum-key)+step; \
    float width=(skew==0.0f ? 2e-13f : 2e-11f)*key+ \
        4e-7f*dot(abs(ray),abs(low)+abs(eyeLow))+ \
        2e-15f*length(eye)*sqrt(key)+2e-6f*length(offset)*sqrt(key); \
    return V(key,error,width); \
}
