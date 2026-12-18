#version 300 es
precision highp float;
layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_uv;
uniform float u_time;
out vec2 v_uv;
void main()
{
    float c = cos(u_time);
    float s = sin(u_time);
    vec2 p = vec2(a_pos.x * c - a_pos.y * s, a_pos.x * s + a_pos.y * c) * 0.72;
    gl_Position = vec4(p, 0.0, 1.0);
    v_uv = a_uv;
}
