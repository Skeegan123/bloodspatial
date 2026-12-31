float energy(vec2 d,vec2 ab,float c) {
    float e=d.y-ab.y*d.x;
    return ab.x<0 ? -ab.x*d.x*d.x+c*e*e :
           dot(vec2(ab.x*d.x+ab.y*d.y,ab.y*d.x+c*d.y),d);
}
