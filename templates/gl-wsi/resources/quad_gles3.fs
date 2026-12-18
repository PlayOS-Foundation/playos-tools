#version 300 es
precision highp float;
in vec2 v_uv;
uniform float u_time;
uniform float u_tint;
out vec4 out_color;
void main()
{
    vec3 rainbow = 0.5 + 0.5 * cos(u_time + vec3(0.0, 2.0, 4.0) + v_uv.xyx * 3.0);
    vec3 col = mix(rainbow, vec3(1.0, 0.85, 0.2), u_tint * 0.45);
    out_color = vec4(col, 1.0);
}
