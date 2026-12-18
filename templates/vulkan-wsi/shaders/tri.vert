#version 450
layout(push_constant) uniform Push {
    float angle;
    float tint;
} pc;
layout(location = 0) out vec3 frag_color;
void main()
{
    vec2 pos[3] = vec2[3](vec2(0.0, -0.65), vec2(0.62, 0.55), vec2(-0.62, 0.55));
    vec3 col[3] = vec3[3](vec3(1.0, 0.25, 0.25), vec3(0.25, 1.0, 0.35), vec3(0.25, 0.45, 1.0));
    float c = cos(pc.angle);
    float s = sin(pc.angle);
    vec2 p = pos[gl_VertexIndex];
    p = vec2(p.x * c - p.y * s, p.x * s + p.y * c) * 0.9;
    gl_Position = vec4(p, 0.0, 1.0);
    frag_color = mix(col[gl_VertexIndex], vec3(1.0, 0.85, 0.2), pc.tint * 0.45);
}
